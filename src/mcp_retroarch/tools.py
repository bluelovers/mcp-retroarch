from __future__ import annotations

import asyncio
import base64
import datetime
import json
import mcp.types as types
import struct
import time
import uuid
from collections import OrderedDict
from dataclasses import dataclass
from mcp.server.lowlevel import Server
from mcp_retroarch.client.native_mcp import NativeMCPClient
from mcp_retroarch.probe import format_probe_report, probe_all
from mcp_retroarch.client.retroarch import RetroArchClient
from mcp_retroarch.client.retropad import RetropadClient
from mcp_retroarch.shared.capture.image import png_image_content
from mcp_retroarch.shared.capture.native_call import try_native_call
from mcp_retroarch.shared.capture.polling import (
    SCREENSHOT_MATCH_WINDOW_SECONDS,
    poll_screenshot_matches,
)
from mcp_retroarch.shared.config.settings import env_flag, env_int, env_int_or_none
from mcp_retroarch.shared.protocol.memory import MEMORY_MAX_BYTES, format_memory_hex_bytes
from mcp_retroarch.shared.protocol.retropad import (
    BUTTON_IDS,
    PLAYER_INDEX_MAX,
    PLAYER_INDEX_MIN,
    canonical_button_name,
    player_index_from,
)
from typing import Any, NamedTuple

# ──────────────────────────────────────────────────────────────────────────────
# Cross-cutting transport and protocol rules live in SERVER_INSTRUCTIONS (sent
# once via MCP initialize), so each tool description only states what is unique
# to that tool: purpose, when to use it vs siblings, key caveats/side effects,
# and return format. Parameter descriptions cover units, defaults, and non-obvious
# constraints without repeating JSON Schema bounds.
# ──────────────────────────────────────────────────────────────────────────────

SERVER_INSTRUCTIONS = (
    "RetroArch MCP server:\n"
    "• Network Gamepad: fire-and-forget input. Two rules: "
    "(1) LATCHING — buttons and analog values persist until released or zeroed; "
    "(2) ONE DATAGRAM PER FRAME — at most one queued message is applied per frame per player "
    "(for frame-accurate scripting, pause and alternate one input call with retroarch_frame_advance).\n"
    "Run retroarch_probe at least once before issuing commands — it reports each channel's reachability and, when one is closed, the setting to enable.\n"
    "Memory spaces: `*_memory` uses the libretro core system memory map (preferred); `*_ram` uses the CHEEVOS "
    "(achievements) space (fallback on 'no memory map defined'). Addresses are not interchangeable across APIs or cores.\n"
    "Memory writes disable hardcore mode for the session. Save states bind to the exact ROM and core version."
)

BUTTON_NAME_LIST = ", ".join(BUTTON_IDS)

_BUTTONS_SCHEMA: dict[str, Any] = {
    "type": "array",
    "items": {"type": "string"},
    "minItems": 1,
    "description": (
        f"RetroPad button names (case-insensitive): {BUTTON_NAME_LIST}. "
        "On PlayStation cores: b=Cross, a=Circle, y=Square, x=Triangle."
    ),
}

_PLAYER_SCHEMA: dict[str, Any] = {
    "type": "integer",
    "minimum": PLAYER_INDEX_MIN,
    "maximum": PLAYER_INDEX_MAX,
    "default": PLAYER_INDEX_MIN,
    "description": "0-based player index.",
}

# The input tools can piggyback a GET_FRAME capture on their reply; the
# deployment-wide defaults are environment settings so hosts can opt in
# without every caller passing the flag or size.
_INPUT_CAPTURE_FRAME_ENV = "RETROARCH_INPUT_CAPTURE_FRAME"
_INPUT_FRAME_SIZE_ENV = "RETROARCH_INPUT_FRAME_SIZE"

_CAPTURE_FRAME_SCHEMA: dict[str, Any] = {
    "type": "boolean",
    "description": (
        "Attach current frame screenshot if available; "
        f"(default: {_INPUT_CAPTURE_FRAME_ENV})"
    ),
}

_FRAME_SIZE_SCHEMA: dict[str, Any] = {
    "type": "integer",
    "minimum": 64,
    "maximum": 640,
    "description": (
        "The longest side of the captured frame screenshot in pixels; "
        f"(default: {_INPUT_FRAME_SIZE_ENV} or 320). "
        "Set 640 when on-screen text must be read — smaller sizes leave the characters "
        "unrecognizable, so the reading comes out wrong."
    ),
}

_ADVANCE_FRAMES_SCHEMA: dict[str, Any] = {
    "type": "integer",
    "minimum": 1,
    "description": (
        "Frames to run after the input, before any capture — lets the screen catch up "
        "(a move finishes) instead of capturing mid-action; a running game resumes "
        "afterwards, a paused one stays paused (keep_paused opts out)."
    ),
}

_KEEP_PAUSED_SCHEMA: dict[str, Any] = {
    "type": "boolean",
    "default": False,
    "description": (
        "With the call's advance_frames: skip the state check and the auto-resume — the "
        "call ends paused and the reply says so; no effect without it."
    ),
}

_HOLD_MS_SCHEMA: dict[str, Any] = {
    "type": "integer",
    "minimum": 16,
    "maximum": 5000,
    "default": 100,
    "description": "Wall-clock ms (~6 frames at 60 fps; <50 ms risks missed polls).",
}

_REPEAT_SCHEMA: dict[str, Any] = {
    "type": "integer",
    "minimum": 1,
    "default": 1,
    "description": (
        "Run back to back this many times; no extra gap between runs."
    ),
}

_STEP_ADVANCE_FRAMES_SCHEMA: dict[str, Any] = {
    **_ADVANCE_FRAMES_SCHEMA,
    "description": (
        "Frames to run after this step's taps, before the next one — lets the screen "
        "catch up mid-sequence; always returns to running so the next step's hold works."
    ),
}

_SEQUENCE_STEP_SCHEMA: dict[str, Any] = {
    "type": "object",
    "required": ["buttons"],
    "properties": {
        "buttons": _BUTTONS_SCHEMA,
        "hold_ms": _HOLD_MS_SCHEMA,
        "repeat": _REPEAT_SCHEMA,
        "advance_frames": _STEP_ADVANCE_FRAMES_SCHEMA,
    },
    "additionalProperties": False,
}

_PRESS_STEP_SCHEMA: dict[str, Any] = {
    "type": "object",
    "required": ["buttons"],
    "properties": {
        "buttons": _BUTTONS_SCHEMA,
        "frames": {
            "type": "integer",
            "minimum": 1,
            "default": 1,
            "description": "Frames this step's buttons are held.",
        },
        "repeat": _REPEAT_SCHEMA,
    },
    "additionalProperties": False,
}


def _sequence_input_schema(step_schema: dict[str, Any]) -> dict[str, Any]:
    """Both sequence tools' input: their step shape plus the run's repeat, player and frame capture."""
    return {
        "type": "object",
        "required": ["steps"],
        "properties": {
            "steps": {
                "type": "array",
                "minItems": 1,
                "items": step_schema,
                "description": "The steps to run, in order.",
            },
            "repeat": _REPEAT_SCHEMA,
            "player": _PLAYER_SCHEMA,
            "capture_frame": _CAPTURE_FRAME_SCHEMA,
            "frame_size": _FRAME_SIZE_SCHEMA,
            "advance_frames": _ADVANCE_FRAMES_SCHEMA,
            "keep_paused": _KEEP_PAUSED_SCHEMA,
        },
        "additionalProperties": False,
    }


TOOLS: list[types.Tool] = [
    # ── Connectivity & introspection ────────────────────────────────────────

    types.Tool(
        name="retroarch_ping",
        description="Check NCI connectivity and return the RetroArch version.",
        inputSchema={"type": "object", "properties": {}},
    ),
    types.Tool(
        name="retroarch_probe",
        description=(
            "Check reachability of the NCI, Network Gamepad, and built-in MCP channels. "
            "The gamepad probe zeroes that player's latched input (a no-op when nothing is latched)."
        ),
        inputSchema={
            "type": "object",
            "properties": {
                "player": _PLAYER_SCHEMA,
            },
            "additionalProperties": False,
        },
    ),
    types.Tool(
        name="retroarch_get_status",
        description="Return run state, system ID, game, and CRC32 (or 'No content loaded' at the menu).",
        inputSchema={"type": "object", "properties": {}},
    ),
    types.Tool(
        name="retroarch_get_config",
        description="Read a whitelisted retroarch.cfg key (non-whitelisted keys error; list varies by build).",
        inputSchema={
            "type": "object",
            "required": ["name"],
            "properties": {
                "name": {
                    "type": "string",
                    "minLength": 1,
                    "description": "Case-sensitive key.",
                },
            },
            "additionalProperties": False,
        },
    ),

    # ── Memory reads ────────────────────────────────────────────────────────

    types.Tool(
        name="retroarch_read_memory",
        description=(
            "Read bytes from the core system memory map as a hex dump; "
            "a read crossing a region boundary may return fewer bytes."
        ),
        inputSchema={
            "type": "object",
            "required": ["address", "length"],
            "properties": {
                "address": {
                    "type": "integer",
                    "minimum": 0,
                    "description": "Start address (e.g. SNES WRAM 0x7E0000, GBA EWRAM 0x02000000, Genesis RAM 0xFF0000).",
                },
                "length": {
                    "type": "integer",
                    "minimum": 1,
                    "maximum": MEMORY_MAX_BYTES,
                },
            },
            "additionalProperties": False,
        },
    ),
    types.Tool(
        name="retroarch_read_ram",
        description=(
            "Read bytes from the CHEEVOS address space as a hex dump; "
            "a read crossing a region boundary may return fewer bytes."
        ),
        inputSchema={
            "type": "object",
            "required": ["address", "length"],
            "properties": {
                "address": {
                    "type": "integer",
                    "minimum": 0,
                    "description": "Start address in CHEEVOS space (e.g. SNES WRAM 0x000000).",
                },
                "length": {
                    "type": "integer",
                    "minimum": 1,
                    "maximum": MEMORY_MAX_BYTES,
                },
            },
            "additionalProperties": False,
        },
    ),

    # ── Memory writes ───────────────────────────────────────────────────────

    types.Tool(
        name="retroarch_write_memory",
        description=(
            "Write bytes to the core system memory map. "
            "DESTRUCTIVE; stops at read-only boundaries."
        ),
        inputSchema={
            "type": "object",
            "required": ["address", "bytes"],
            "properties": {
                "address": {
                    "type": "integer",
                    "minimum": 0,
                    "description": "Start address in core system memory map.",
                },
                "bytes": {
                    "type": "array",
                    "items": {"type": "integer", "minimum": 0, "maximum": 255},
                    "minItems": 1,
                    "maxItems": MEMORY_MAX_BYTES,
                },
            },
            "additionalProperties": False,
        },
    ),
    types.Tool(
        name="retroarch_write_ram",
        description=(
            "Write bytes to the CHEEVOS address space. "
            "DESTRUCTIVE; no ack—verify with retroarch_read_ram."
        ),
        inputSchema={
            "type": "object",
            "required": ["address", "bytes"],
            "properties": {
                "address": {
                    "type": "integer",
                    "minimum": 0,
                    "description": "Start address in CHEEVOS space.",
                },
                "bytes": {
                    "type": "array",
                    "items": {"type": "integer", "minimum": 0, "maximum": 255},
                    "minItems": 1,
                    "maxItems": MEMORY_MAX_BYTES,
                },
            },
            "additionalProperties": False,
        },
    ),

    # ── Emulator control ───────────────────────────────────────────────────

    types.Tool(
        name="retroarch_pause_toggle",
        description="Toggle between playing and paused (no separate pause/unpause exists).",
        inputSchema={"type": "object", "properties": {}},
    ),
    types.Tool(
        name="retroarch_frame_advance",
        description="Step forward one frame and stay paused; only works while paused (silently ignored when running).",
        inputSchema={"type": "object", "properties": {}},
    ),
    types.Tool(
        name="retroarch_get_frame",
        description="Return the running content's current frame as an inline PNG.",
        inputSchema={
            "type": "object",
            "properties": {
                "frame_size": _FRAME_SIZE_SCHEMA,
            },
            "additionalProperties": False,
        },
    ),
    types.Tool(
        name="retroarch_reset",
        description="Soft-reset the loaded game (reset button, not power cycle): discards unsaved progress; RAM/cart state may persist.",
        inputSchema={"type": "object", "properties": {}},
    ),
    types.Tool(
        name="retroarch_screenshot",
        description="Trigger a PNG screenshot;",
        inputSchema={"type": "object", "properties": {}},
    ),
    types.Tool(
        name="retroarch_screenshot_result",
        description="Fetch the PNG image(s) for a capture ID returned by retroarch_screenshot.",
        inputSchema={
            "type": "object",
            "required": ["id"],
            "properties": {
                "id": {
                    "type": "string",
                    "description": "Capture ID from retroarch_screenshot.",
                },
            },
            "additionalProperties": False,
        },
    ),
    types.Tool(
        name="retroarch_show_message",
        description="Show a single-line OSD notification for ~3s; a new message replaces the previous.",
        inputSchema={
            "type": "object",
            "required": ["message"],
            "properties": {
                "message": {
                    "type": "string",
                    "minLength": 1,
                    "description": r"Single-line UTF-8 text (≤80 chars recommended); newlines (\n/\r) truncate the message.",
                },
            },
            "additionalProperties": False,
        },
    ),

    # ── Save state ─────────────────────────────────────────────────────────

    types.Tool(
        name="retroarch_save_state_current",
        description=(
            "Save state to the current slot (0–9), overwriting it. "
            "No direct save-to-slot exists—use retroarch_state_slot_plus/minus."
        ),
        inputSchema={"type": "object", "properties": {}},
    ),
    types.Tool(
        name="retroarch_load_state_current",
        description=(
            "Load state from the current slot (0–9), replacing live state. "
            "Empty slots are silently ignored. Use retroarch_load_state_slot to avoid moving the slot pointer."
        ),
        inputSchema={"type": "object", "properties": {}},
    ),
    types.Tool(
        name="retroarch_load_state_slot",
        description=(
            "Load state from an explicit slot without changing the current-slot pointer. "
            "Empty slots still report success—verify with a memory read or screenshot."
        ),
        inputSchema={
            "type": "object",
            "required": ["slot"],
            "properties": {
                "slot": {
                    "type": "integer",
                    "minimum": 0,
                    "description": "Slot number (typically 0–9; out-of-range slots silently no-op).",
                },
            },
            "additionalProperties": False,
        },
    ),
    types.Tool(
        name="retroarch_state_slot_plus",
        description="Increment the current save-slot pointer (wraps 9 → 0); the new slot is not reported.",
        inputSchema={"type": "object", "properties": {}},
    ),
    types.Tool(
        name="retroarch_state_slot_minus",
        description="Decrement the current save-slot pointer (wraps 0 → 9); the new slot is not reported.",
        inputSchema={"type": "object", "properties": {}},
    ),

    # ── Game-pad input (Network RetroPad) ──────────────────────────────────

    types.Tool(
        name="retroarch_input_press",
        description=(
            "Latch RetroPad button(s) down until released. Use retroarch_input_tap for simple presses."
        ),
        inputSchema={
            "type": "object",
            "required": ["buttons"],
            "properties": {
                "buttons": _BUTTONS_SCHEMA,
                "player": _PLAYER_SCHEMA,
                "capture_frame": _CAPTURE_FRAME_SCHEMA,
                "frame_size": _FRAME_SIZE_SCHEMA,
                "advance_frames": _ADVANCE_FRAMES_SCHEMA,
                "keep_paused": _KEEP_PAUSED_SCHEMA,
            },
            "additionalProperties": False,
        },
    ),
    types.Tool(
        name="retroarch_input_release",
        description="Release latched RetroPad button(s).",
        inputSchema={
            "type": "object",
            "required": ["buttons"],
            "properties": {
                "buttons": _BUTTONS_SCHEMA,
                "player": _PLAYER_SCHEMA,
                "capture_frame": _CAPTURE_FRAME_SCHEMA,
                "frame_size": _FRAME_SIZE_SCHEMA,
                "advance_frames": _ADVANCE_FRAMES_SCHEMA,
                "keep_paused": _KEEP_PAUSED_SCHEMA,
            },
            "additionalProperties": False,
        },
    ),
    types.Tool(
        name="retroarch_input_release_all",
        description="Release all buttons and both analog sticks for a player.",
        inputSchema={
            "type": "object",
            "properties": {
                "player": _PLAYER_SCHEMA,
                "capture_frame": _CAPTURE_FRAME_SCHEMA,
                "frame_size": _FRAME_SIZE_SCHEMA,
                "advance_frames": _ADVANCE_FRAMES_SCHEMA,
                "keep_paused": _KEEP_PAUSED_SCHEMA,
            },
            "additionalProperties": False,
        },
    ),
    types.Tool(
        name="retroarch_input_set_analog",
        description="Set one analog stick's X/Y position.",
        inputSchema={
            "type": "object",
            "required": ["stick", "x", "y"],
            "properties": {
                "stick": {
                    "type": "string",
                    "enum": ["left", "right"],
                },
                "x": {
                    "type": "integer",
                    "minimum": -32768,
                    "maximum": 32767,
                    "description": "-32768=left, 0=center, 32767=right.",
                },
                "y": {
                    "type": "integer",
                    "minimum": -32768,
                    "maximum": 32767,
                    "description": "-32768=up, 0=center, 32767=down.",
                },
                "player": _PLAYER_SCHEMA,
                "capture_frame": _CAPTURE_FRAME_SCHEMA,
                "frame_size": _FRAME_SIZE_SCHEMA,
                "advance_frames": _ADVANCE_FRAMES_SCHEMA,
                "keep_paused": _KEEP_PAUSED_SCHEMA,
            },
            "additionalProperties": False,
        },
    ),
    types.Tool(
        name="retroarch_input_tap",
        description=(
            "Press, hold for hold_ms, then release; running only—do not use while paused "
            "(compose retroarch_input_press / retroarch_frame_advance / retroarch_input_release instead). "
            'Example — press a twice: {"buttons": ["a"], "repeat": 2}.'
        ),
        inputSchema={
            "type": "object",
            "required": ["buttons"],
            "properties": {
                "buttons": _BUTTONS_SCHEMA,
                "hold_ms": _HOLD_MS_SCHEMA,
                "repeat": _REPEAT_SCHEMA,
                "player": _PLAYER_SCHEMA,
                "capture_frame": _CAPTURE_FRAME_SCHEMA,
                "frame_size": _FRAME_SIZE_SCHEMA,
                "advance_frames": _ADVANCE_FRAMES_SCHEMA,
                "keep_paused": _KEEP_PAUSED_SCHEMA,
            },
            "additionalProperties": False,
        },
    ),
    types.Tool(
        name="retroarch_input_sequence",
        description=(
            "Run an ordered sequence of taps: each step presses its buttons for hold_ms, then releases; "
            "a step repeats on its own and the whole sequence repeats via repeat. "
            "Wall-clock (running only), like retroarch_input_tap; a step's buttons land on consecutive "
            "frames rather than one frame. "
            'Example — (up×2, left×2)×2: {"steps": [{"buttons": ["up"], "repeat": 2}, '
            '{"buttons": ["left"], "repeat": 2}], "repeat": 2}.'
        ),
        inputSchema=_sequence_input_schema(_SEQUENCE_STEP_SCHEMA),
    ),
    types.Tool(
        name="retroarch_press_sequence",
        description=(
            "Run an ordered sequence of frame-exact holds: each step holds its buttons together for its "
            "frames, then lets go; the run works while paused. Long runs time out — keep the total near "
            "300 frames (5s at 60 fps). "
            'Example — (up+right)×2, 8 frames each: '
            '{"steps": [{"buttons": ["up", "right"], "repeat": 2, "frames": 8}]}.'
        ),
        inputSchema=_sequence_input_schema(_PRESS_STEP_SCHEMA),
    ),

    # ── Built-in MCP server bridge (native HTTP channel) ──────────────────

    types.Tool(
        name="retroarch_native_list_tools",
        description="List the tools and inputSchemas exposed by RetroArch's built-in MCP server.",
        inputSchema={"type": "object", "properties": {}},
    ),
    types.Tool(
        name="retroarch_native_call",
        description=(
            "Invoke a tool on RetroArch's built-in MCP server (prefer the curated retroarch_* tools when available); "
            "call retroarch_native_list_tools first."
        ),
        inputSchema={
            "type": "object",
            "required": ["name"],
            "properties": {
                "name": {
                    "type": "string",
                    "minLength": 1,
                    "description": "Case-sensitive tool name from retroarch_native_list_tools.",
                },
                "arguments": {
                    "type": "object",
                    "description": "Object matching the tool's inputSchema (omit if none).",
                },
            },
            "additionalProperties": False,
        },
    ),
]


def _addr_hex(n: int) -> str:
    return f"0x{n:04X}"


def _ok(text: str) -> list[types.TextContent]:
    return [types.TextContent(type="text", text=text)]


def _screenshot_candidate_from(anchor: str) -> str | None:
    """RetroArch keeps its per-install folders (system/, saves/, states/,
    logs/) as siblings directly under the install root, and screenshots is
    conventionally the same kind of sibling — so the install root is the
    parent of any of those, and the screenshot directory is the root plus a
    'screenshots' subdirectory (e.g. 'D:/.../RetroArch-Win64/screenshots').
    Returns None when the anchor has no parent directory.
    """
    sep = "\\" if "\\" in anchor else "/"
    stripped = anchor.rstrip("/\\")
    idx = stripped.rfind(sep)
    if idx <= 0:
        return None
    return f"{stripped[:idx]}{sep}screenshots"


async def _screenshot_directory_candidates(ra: RetroArchClient) -> list[str]:
    """Derive de-duplicated candidate screenshot-directory paths from the
    NCI-exposed path keys via the install-root sibling convention."""
    candidates: list[str] = []
    for anchor in ("system_directory", "savefile_directory", "savestate_directory", "log_dir"):
        try:
            value = await ra.get_config_param(anchor)
        except (ValueError, TimeoutError, OSError):
            continue
        if value == "unsupported":
            continue
        candidate = _screenshot_candidate_from(value)
        if candidate is not None and candidate not in candidates:
            candidates.append(candidate)
    return candidates


async def _screenshot_directory_reply(ra: RetroArchClient) -> str:
    """screenshot_directory is deliberately absent from RetroArch's NCI
    whitelist — the NCI answers 'unsupported' rather than timing out — so
    the NCI read is attempted first (some builds may expose it) and, failing
    that, candidate paths are derived from the install-root sibling
    convention via the NCI-exposed path keys, without opening the GUI.
    """
    try:
        value = await ra.get_config_param("screenshot_directory")
    except (ValueError, TimeoutError, OSError):
        value = "unsupported"
    if value != "unsupported":
        return f"screenshot_directory = {value}"

    candidates = await _screenshot_directory_candidates(ra)
    if not candidates:
        return (
            "screenshot_directory is not exposed by the NCI whitelist and no "
            "derivable path anchor (system_directory / savefile_directory / "
            "savestate_directory / log_dir) is available — check RetroArch's "
            "GUI (Settings → Directory → Screenshots)."
        )
    lines = "\n".join(f"  {c}" for c in candidates)
    return (
        "screenshot_directory is not exposed by the NCI whitelist — derived "
        "candidate path(s) from the install-root sibling convention "
        f"(not NCI-confirmed; check the GUI for the definitive value):\n{lines}"
    )


@dataclass(frozen=True)
class _ScreenshotCapture:
    """One capture-ID cache entry: the capture moment, plus the written PNG's
    path when the built-in MCP server's SCREENSHOT reported one — an NCI
    fire-and-forget capture has no path, and its file is found by matching
    freshly-written PNGs against the timestamp."""

    timestamp: float
    file_path: str | None


# The NCI's SCREENSHOT command is fire-and-forget and carries no identifier,
# and RetroArch's filename timestamp only has second resolution — so the
# server records the capture moment itself under an opaque ID. Multiple
# captures can land in the same second; the ID is what ties one caller's
# request to its own moment. LRU-style: bounded to the most recent entries
# (default 50), a successful lookup refreshes an entry's recency, and the
# cap is relaxable through the MCP server environment setting
# RETROARCH_SCREENSHOT_ID_CACHE_LIMIT.
_SCREENSHOT_ID_CACHE: OrderedDict[str, _ScreenshotCapture] = OrderedDict()

_SCREENSHOT_ID_CACHE_LIMIT_DEFAULT = 50
_SCREENSHOT_ID_RECENT_LIST_LIMIT = 5
_SCREENSHOT_RESULT_WRITE_WAIT_SECONDS = 5.0
# The get-frame wrapper's NCI fallback resolves inside a shorter window than
# the standalone result flow's ~5s poll: its caller asked for one frame now.
_GET_FRAME_NCI_WAIT_SECONDS = 3.0


def _screenshot_id_cache_limit() -> int:
    """The capture-ID cache cap, relaxable per deployment through the MCP
    server environment setting RETROARCH_SCREENSHOT_ID_CACHE_LIMIT.
    """
    return env_int("RETROARCH_SCREENSHOT_ID_CACHE_LIMIT", _SCREENSHOT_ID_CACHE_LIMIT_DEFAULT)


def _register_screenshot_capture(file_path: str | None = None) -> str:
    """Record a screenshot capture's timestamp under a fresh opaque ID —
    plus the written PNG's path when the built-in MCP server reported one —
    evicting the least-recently-used entry once the cache exceeds its cap."""
    capture_id = uuid.uuid4().hex[:8]
    _SCREENSHOT_ID_CACHE[capture_id] = _ScreenshotCapture(timestamp=time.time(), file_path=file_path)
    while len(_SCREENSHOT_ID_CACHE) > _screenshot_id_cache_limit():
        _SCREENSHOT_ID_CACHE.popitem(last=False)
    return capture_id


def _screenshot_file_from_native(result: dict[str, Any]) -> str | None:
    """The written PNG's path from the built-in server's SCREENSHOT result:
    alongside the inline image, the server answers with a text block carrying
    the absolute file path. Returns None when the result carries no text block."""
    for block in result.get("content") or []:
        if block.get("type") == "text":
            text = (block.get("text") or "").strip()
            if text:
                return text
    return None


async def _screenshot_capture_response(ra: RetroArchClient, native: NativeMCPClient) -> list[types.ContentBlock]:
    """Capture a screenshot through whichever channel can deliver it.

    The built-in MCP server's SCREENSHOT answers synchronously with the
    inline image and the written PNG's path, so the capture ID is registered
    tied to a known file and retroarch_screenshot_result reads it directly.
    The NCI fire-and-forget flow (resolved later by timestamp matching) is
    the fallback for when that channel is absent or fails — stable builds,
    which have no built-in server, can only use it.
    """
    result = await try_native_call(native, "SCREENSHOT")
    if result is not None:
        capture_id = _register_screenshot_capture(_screenshot_file_from_native(result))
        note = _ok(
            f"Screenshot captured — ID: {capture_id}. "
            "The PNG is embedded below and its file path is cached with this ID; "
            "retroarch_screenshot_result resolves it."
        )
        return [*note, *_native_result_blocks(result)]
    capture_id = _register_screenshot_capture()
    await ra.screenshot()
    return _ok(
        f"Screenshot capture requested — ID: {capture_id}. "
        "Call retroarch_screenshot_result with this ID to retrieve the image(s)."
    )


def _png_dimensions(data: bytes) -> tuple[int, int]:
    """PNG IHDR carries width/height as big-endian uint32 immediately after
    the signature and chunk header, so the wrapper can report dimensions the
    way the built-in server's GET_FRAME does, without a decoder dependency."""
    return struct.unpack(">II", data[16:24])


def _get_frame_blocks(data: bytes, file_path: str | None) -> list[types.ContentBlock]:
    """One frame reported the way the built-in server's GET_FRAME does:
    inline PNG plus a single text block carrying `GET_FRAME <w>x<h>`;
    the NCI fallback appends the written file's path to that same text."""
    width, height = _png_dimensions(data)
    text = f"GET_FRAME {width}x{height}"
    if file_path is not None:
        text = f"{text}\n{file_path}"
    return [
        png_image_content(data),
        types.TextContent(type="text", text=text),
    ]


async def _get_frame_response(native: NativeMCPClient, ra: RetroArchClient, size: int | None = None) -> list[types.ContentBlock]:
    """Return the running content's current frame.

    The built-in MCP server's GET_FRAME answers synchronously with the
    frame; when that channel fails the NCI screenshot flow stands in, its
    file resolved against the candidate directories within a 3-second
    window. Both channels report identically (inline PNG plus the
    `GET_FRAME <w>x<h>` text, plus the file path for the NCI fallback).
    A miss is an error rather than empty content: the caller asked
    for one frame, so failing loud beats returning nothing.

    `size` bounds the longest side of the captured image (the built-in
    server's GET_FRAME takes a `size` argument, 64–640); None leaves it
    to the server's own default.
    """
    arguments: dict[str, Any] | None = {"size": size} if size is not None else None
    result = await try_native_call(native, "GET_FRAME", arguments)
    if result is not None:
        images = [block for block in _native_result_blocks(result) if isinstance(block, types.ImageContent)]
        if images:
            return _get_frame_blocks(base64.b64decode(images[0].data), None)
    capture_id = _register_screenshot_capture()
    await ra.screenshot()
    candidates = await _screenshot_directory_candidates(ra)
    capture_time = _SCREENSHOT_ID_CACHE[capture_id].timestamp
    matches = await poll_screenshot_matches(candidates, capture_time, _GET_FRAME_NCI_WAIT_SECONDS)
    if not matches:
        raise RuntimeError(
            f"no frame available: the built-in MCP server's GET_FRAME failed and no screenshot file "
            f"appeared within {_GET_FRAME_NCI_WAIT_SECONDS:g}s of capture ID {capture_id}"
        )
    _, path = matches[0]
    with open(path, "rb") as fh:
        return _get_frame_blocks(fh.read(), path)


class _SequenceStep(NamedTuple):
    """One sequence step: its resolved buttons, how often it repeats, its hold —
    milliseconds for the wall-clock run, frames for the PRESS run — and its own
    frame advance (the wall-clock run's steps only)."""

    buttons: tuple[str, ...]
    repeat: int
    duration: int
    advance: int = 0


def _sequence_steps(raw_steps: list[Any], duration_key: str, duration_default: int) -> list[_SequenceStep]:
    """The run's steps with every button name resolved to its RetroPad name up front.

    A mistyped name in a late step must fail before any input is sent, not
    partway through the sequence.
    """
    steps: list[_SequenceStep] = []
    for raw in raw_steps:
        steps.append(
            _SequenceStep(
                buttons=tuple(canonical_button_name(name) for name in raw["buttons"]),
                repeat=int(raw.get("repeat", 1)),
                duration=int(raw.get(duration_key, duration_default)),
                advance=int(raw.get("advance_frames", 0)),
            )
        )
    return steps


def _sequence_summary(steps: list[_SequenceStep], unit: str) -> str:
    """The run as one line: each step's buttons, its repeat above one, and its hold."""
    parts: list[str] = []
    for step in steps:
        label = "+".join(step.buttons)
        if step.repeat > 1:
            label = f"{label}×{step.repeat}"
        parts.append(f"{label}({step.duration}{unit})")
    return " → ".join(parts)


def _input_frame_size_request(arguments: dict[str, Any]) -> int | None:
    """The longest-side pixel size for the input tool's GET_FRAME capture: the
    per-call `frame_size` argument wins when present, otherwise the deployment
    default comes from RETROARCH_INPUT_FRAME_SIZE. Returns None when neither is
    set so the built-in server applies its own default (320)."""
    requested = arguments.get("frame_size")
    if requested is not None:
        return int(requested)
    return env_int_or_none(_INPUT_FRAME_SIZE_ENV)


def _input_capture_frame_requested(arguments: dict[str, Any]) -> bool:
    """Whether an input tool should also return the current frame: the
    per-call `capture_frame` argument wins when present, otherwise the
    deployment default comes from RETROARCH_INPUT_CAPTURE_FRAME."""
    requested = arguments.get("capture_frame")
    if requested is not None:
        return bool(requested)
    return env_flag(_INPUT_CAPTURE_FRAME_ENV)


def _advance_frames_failed(ran: int, frames: int, reason: str) -> str:
    """The failure note, saying how far the run got when it stopped partway."""
    where = f" after {ran} of {frames} frames" if ran else ""
    return f"advance_frames failed{where}: {reason}"


async def _input_advance_frames(
    native: NativeMCPClient,
    ra: RetroArchClient,
    frames: int,
    keep_paused: bool,
) -> str:
    """Run `frames` frames through the built-in server's RUN_FRAMES after the input.

    RUN_FRAMES finishes paused, so the pre-run state is read first and a run that
    started playing is resumed afterwards; `keep_paused` skips both the check and
    the restore. Answers the reply's trailing note: the frames run and the state
    found, or the failure.
    """
    pre_state: str | None = None
    detect_failure: str | None = None
    if not keep_paused:
        try:
            pre_state = (await ra.get_status()).state
        except (OSError, TimeoutError, RuntimeError, ValueError) as err:
            detect_failure = str(err)
    ran, failure = await native.run_frames(frames)
    if failure is not None:
        return _advance_frames_failed(ran, frames, failure)
    advanced = f"advanced {frames} frames"
    if keep_paused:
        return f"{advanced}; paused — resume with retroarch_pause_toggle"
    if detect_failure:
        return (
            f"{advanced}; state check failed ({detect_failure}) — may now be paused; "
            "resume with retroarch_pause_toggle"
        )
    summary = f"{advanced} (was: {pre_state})"
    if pre_state == "playing":
        await ra.pause_toggle()
    return summary


async def _input_reply(
    text: str,
    arguments: dict[str, Any],
    native: NativeMCPClient,
    ra: RetroArchClient,
) -> list[types.ContentBlock]:
    """An input tool's reply: the action's text, the optional frame advance, plus
    the current frame when requested. A failure after the input went out degrades
    to text — a landed action must not turn into an error."""
    reply_text = text
    advance = int(arguments.get("advance_frames", 0))
    if advance:
        # The input already went out: the note carries the frames run and the state
        # found (or the failure) instead of raising.
        note = await _input_advance_frames(
            native,
            ra,
            advance,
            keep_paused=bool(arguments.get("keep_paused", False)),
        )
        reply_text = f"{text} — {note}"
    blocks = _ok(reply_text)
    if not _input_capture_frame_requested(arguments):
        return blocks
    try:
        frame_blocks = await _get_frame_response(native, ra, _input_frame_size_request(arguments))
        return [*blocks, *frame_blocks]
    except (OSError, TimeoutError, RuntimeError, ValueError):
        return blocks


async def _screenshot_result_response(ra: RetroArchClient, capture_id: str) -> list[types.ContentBlock]:
    """Resolve a capture ID to the screenshot image(s) it refers to: a
    built-in-channel capture's cache entry already holds the written PNG's
    path, so the file is read directly; an NCI fire-and-forget capture
    resolves by matching freshly-written PNG files against the capture
    timestamp."""
    if capture_id not in _SCREENSHOT_ID_CACHE:
        # Surface only the five most recent captures (with their moments) so
        # the caller can retry with a live ID without dumping the whole cache.
        recent = list(_SCREENSHOT_ID_CACHE.items())[-_SCREENSHOT_ID_RECENT_LIST_LIMIT:]
        known = ", ".join(
            f"{cid} ({datetime.datetime.fromtimestamp(entry.timestamp).isoformat(sep=' ', timespec='milliseconds')})"
            for cid, entry in recent
        ) or "(none — no screenshot captured yet)"
        return _ok(f"Unknown screenshot capture ID '{capture_id}' — five most recent: {known}")
    # LRU: a successful lookup refreshes the entry's recency.
    _SCREENSHOT_ID_CACHE.move_to_end(capture_id)
    entry = _SCREENSHOT_ID_CACHE[capture_id]
    capture_time = entry.timestamp
    file_path = entry.file_path
    if file_path is not None:
        # The built-in channel already established the file, so no
        # candidate-directory scan is needed; a vanished file falls through
        # to the timestamp matching below.
        try:
            with open(file_path, "rb") as fh:
                data = fh.read()
        except OSError:
            pass
        else:
            summary = f"Screenshot file for capture ID '{capture_id}':\n  {file_path}"
            return [
                types.TextContent(type="text", text=summary),
                png_image_content(data),
            ]

    candidates = await _screenshot_directory_candidates(ra)
    matches = await poll_screenshot_matches(candidates, capture_time, _SCREENSHOT_RESULT_WRITE_WAIT_SECONDS)

    if not matches:
        return _ok(
            "No screenshot file found within ±3s of the capture timestamp — "
            "the PNG write may still be in flight, or no candidate screenshot "
            "directory exists (check RetroArch's Settings → Directory → Screenshots)."
        )

    summary = (
        f"Matched {len(matches)} screenshot file(s) within ±{SCREENSHOT_MATCH_WINDOW_SECONDS:g}s "
        "of the capture timestamp:\n" + "\n".join(f"  {path}" for _, path in matches)
    )
    blocks: list[types.ContentBlock] = [types.TextContent(type="text", text=summary)]
    for _, path in matches:
        with open(path, "rb") as fh:
            data = fh.read()
        blocks.append(png_image_content(data))
    return blocks


def _native_result_blocks(result: dict[str, Any]) -> list[types.ContentBlock]:
    """Convert the built-in MCP server's raw tools/call result (plain JSON
    from the HTTP transport) into this server's content blocks.

    The server's text/image blocks map 1:1; an unrecognized block shape is
    surfaced as JSON text so no payload is silently dropped, and an isError
    result gets a leading note so a tool-level failure can't pass as success.
    """
    blocks: list[types.ContentBlock] = []
    for block in result.get("content") or []:
        if block.get("type") == "image":
            blocks.append(
                types.ImageContent(
                    type="image",
                    data=block.get("data", ""),
                    mimeType=block.get("mimeType", "image/png"),
                )
            )
        elif block.get("type") == "text":
            blocks.append(types.TextContent(type="text", text=block.get("text", "")))
        else:
            blocks.append(types.TextContent(type="text", text=json.dumps(block, ensure_ascii=False)))
    if result.get("isError"):
        blocks.insert(
            0,
            types.TextContent(
                type="text",
                text="[isError] the built-in MCP server reported a tool-level failure — the server's message follows",
            ),
        )
    return blocks or _ok(f"the built-in MCP server returned no content: {json.dumps(result, ensure_ascii=False)}")


def register_tools(server: Server, ra: RetroArchClient, pad: RetropadClient, native: NativeMCPClient) -> None:
    @server.list_tools()
    async def list_tools() -> list[types.Tool]:
        return TOOLS

    @server.call_tool()
    async def call_tool(name: str, arguments: dict[str, Any]) -> list[types.ContentBlock]:
        p = arguments

        match name:
            case "retroarch_ping":
                v = await ra.get_version()
                return _ok(f"OK — RetroArch {v}")

            case "retroarch_probe":
                player = player_index_from(p)
                probes = await probe_all(ra, pad, native, player)
                return _ok(format_probe_report(probes))

            case "retroarch_get_status":
                s = await ra.get_status()
                if s.state == "contentless":
                    return _ok("No content loaded")
                return _ok(
                    f"State:  {s.state}\n"
                    f"System: {s.system}\n"
                    f"Game:   {s.game}\n"
                    f"CRC32:  {s.crc32 or '(none reported)'}"
                )

            case "retroarch_get_config":
                if p["name"] == "screenshot_directory":
                    return _ok(await _screenshot_directory_reply(ra))
                v = await ra.get_config_param(p["name"])
                return _ok(f"{p['name']} = {v}")

            case "retroarch_read_memory":
                data = await ra.read_memory(p["address"], p["length"])
                hex_str = format_memory_hex_bytes(data, uppercase=True)
                return _ok(f"{_addr_hex(p['address'])} [{len(data)} bytes]:\n{hex_str}")

            case "retroarch_read_ram":
                data = await ra.read_ram(p["address"], p["length"])
                hex_str = format_memory_hex_bytes(data, uppercase=True)
                return _ok(f"{_addr_hex(p['address'])} [{len(data)} bytes, CHEEVOS]:\n{hex_str}")

            case "retroarch_write_memory":
                n = await ra.write_memory(p["address"], p["bytes"])
                return _ok(f"Wrote {n} bytes → {_addr_hex(p['address'])}")

            case "retroarch_write_ram":
                await ra.write_ram(p["address"], p["bytes"])
                return _ok(f"Wrote {len(p['bytes'])} bytes → {_addr_hex(p['address'])} (CHEEVOS, no ack)")

            case "retroarch_pause_toggle":
                await ra.pause_toggle()
                return _ok("Pause toggled")

            case "retroarch_frame_advance":
                await ra.frame_advance()
                return _ok("Advanced one frame")

            case "retroarch_get_frame":
                return await _get_frame_response(native, ra, _input_frame_size_request(p))

            case "retroarch_reset":
                await ra.reset()
                return _ok("Game reset")

            case "retroarch_screenshot":
                return await _screenshot_capture_response(ra, native)

            case "retroarch_screenshot_result":
                return await _screenshot_result_response(ra, p["id"])

            case "retroarch_show_message":
                await ra.show_message(p["message"])
                return _ok(f"Showed: {p['message']}")

            case "retroarch_save_state_current":
                await ra.save_state_current()
                return _ok("Saved to current slot")

            case "retroarch_load_state_current":
                await ra.load_state_current()
                return _ok("Loaded from current slot")

            case "retroarch_load_state_slot":
                await ra.load_state_slot(p["slot"])
                return _ok(f"Loaded from slot {p['slot']}")

            case "retroarch_state_slot_plus":
                await ra.state_slot_plus()
                return _ok("Incremented current slot")

            case "retroarch_state_slot_minus":
                await ra.state_slot_minus()
                return _ok("Decremented current slot")

            case "retroarch_input_press":
                player = player_index_from(p)
                buttons: list[str] = p["buttons"]
                await pad.press_buttons(buttons, player)
                return await _input_reply(f"Pressed {'+'.join(buttons)} (player {player})", p, native, ra)

            case "retroarch_input_release":
                player = player_index_from(p)
                buttons = p["buttons"]
                await pad.release_buttons(buttons, player)
                return await _input_reply(f"Released {'+'.join(buttons)} (player {player})", p, native, ra)

            case "retroarch_input_release_all":
                player = player_index_from(p)
                await pad.release_all(player)
                return await _input_reply(f"Released all input (player {player})", p, native, ra)

            case "retroarch_input_set_analog":
                player = player_index_from(p)
                await pad.set_analog(p["stick"], p["x"], p["y"], player)
                return await _input_reply(
                    f"Analog {p['stick']} set to ({p['x']}, {p['y']}) (player {player})", p, native, ra
                )

            case "retroarch_input_tap":
                player = player_index_from(p)
                hold_ms = int(p.get("hold_ms", 100))
                repeat = int(p.get("repeat", 1))
                buttons = p["buttons"]
                # Back to back: each tap's own hold is the only pause between taps.
                for _ in range(repeat):
                    await pad.press_buttons(buttons, player)
                    await asyncio.sleep(hold_ms / 1000)
                    await pad.release_buttons(buttons, player)
                return await _input_reply(
                    f"Tapped {'+'.join(buttons)} for {hold_ms}ms × {repeat} (player {player})", p, native, ra
                )

            case "retroarch_input_sequence":
                player = player_index_from(p)
                steps = _sequence_steps(p["steps"], "hold_ms", 100)
                repeat = int(p.get("repeat", 1))
                taps = 0
                step_frames = 0
                step_failure: str | None = None
                for _ in range(repeat):
                    for step in steps:
                        for _ in range(step.repeat):
                            await pad.press_buttons(list(step.buttons), player)
                            await asyncio.sleep(step.duration / 1000)
                            await pad.release_buttons(list(step.buttons), player)
                            taps += 1
                        if step.advance:
                            ran, failure = await native.run_frames(step.advance)
                            step_frames += ran
                            # RUN_FRAMES ends paused; the next step's wall-clock
                            # hold needs the game running again.
                            if ran:
                                await ra.pause_toggle()
                            if failure is not None and step_failure is None:
                                step_failure = (
                                    f"step {'+'.join(step.buttons)}: "
                                    f"{_advance_frames_failed(ran, step.advance, failure)}"
                                )
                summary = _sequence_summary(steps, "ms")
                text = f"Sequence ×{repeat}: {summary} — {taps} taps (player {player})"
                if step_frames:
                    text += f", advanced {step_frames} frames across steps"
                if step_failure:
                    text += f" — {step_failure}"
                return await _input_reply(text, p, native, ra)

            case "retroarch_press_sequence":
                player = player_index_from(p)
                steps = _sequence_steps(p["steps"], "frames", 1)
                repeat = int(p.get("repeat", 1))
                frames = 0
                for _ in range(repeat):
                    for step in steps:
                        for _ in range(step.repeat):
                            await ra.press(player, "+".join(step.buttons), step.duration)
                            frames += step.duration
                summary = _sequence_summary(steps, " frames")
                return await _input_reply(
                    f"Press sequence ×{repeat}: {summary} — {frames} frames (player {player})", p, native, ra
                )

            case "retroarch_native_list_tools":
                surface = await native.list_tools()
                if not surface:
                    return _ok("the built-in MCP server reported an empty tool surface")
                lines: list[str] = []
                for tool in surface:
                    entry = f"  {tool.get('name', '?')}"
                    desc = (tool.get("description") or "").strip()
                    if desc:
                        entry += f" — {desc}"
                    schema = tool.get("inputSchema")
                    if schema is not None:
                        entry += f"\n    inputSchema: {json.dumps(schema, ensure_ascii=False)}"
                    lines.append(entry)
                return _ok(f"built-in MCP server tool surface ({len(surface)} tools):\n" + "\n".join(lines))

            case "retroarch_native_call":
                result = await native.call_tool(p["name"], p.get("arguments"))
                return _native_result_blocks(result)

            case _:
                raise ValueError(f"Unknown tool: {name}")
