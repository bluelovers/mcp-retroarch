from __future__ import annotations

import asyncio
import base64
import datetime
import json
import mcp.types as types
import os
import struct
import time
import uuid
from collections import OrderedDict
from dataclasses import dataclass
from mcp.server.lowlevel import Server
from mcp_retroarch.client.native_mcp import NativeMCPClient
from mcp_retroarch.probe import format_probe_report, probe_all
from mcp_retroarch.client.retroarch import RetroArchClient
from mcp_retroarch.client.retropad import BUTTON_IDS, RetropadClient
from typing import Any

# ──────────────────────────────────────────────────────────────────────────────
# Cross-cutting transport and protocol rules live in SERVER_INSTRUCTIONS (sent
# once via MCP initialize), so each tool description only states what is unique
# to that tool: purpose, when to use it vs siblings, key caveats/side effects,
# and return format. Parameter descriptions cover units, defaults, and non-obvious
# constraints without repeating JSON Schema bounds.
# ──────────────────────────────────────────────────────────────────────────────

SERVER_INSTRUCTIONS = (
    "RetroArch MCP server with three channels:\n"
    "• NCI (UDP 127.0.0.1:55355; `network_cmd_enable = true`): status, config, memory, control, savestates. "
    "Most mutating commands are fire-and-forget UDP (no ack; silently dropped if unreachable)—verify with "
    "retroarch_get_status, memory reads, or screenshots. Commands that await a reply: ping, get_status, "
    "get_config, read_memory, read_ram, write_memory, load_state_slot.\n"
    "• Network Gamepad (UDP 127.0.0.1:55400 + player; `network_remote_enable = true` and "
    "`network_remote_enable_user_p<N+1> = true`): fire-and-forget input. Two rules: "
    "(1) LATCHING — buttons and analog values persist until released or zeroed; "
    "(2) ONE DATAGRAM PER FRAME — at most one queued message is applied per frame per player "
    "(for frame-accurate scripting, pause and alternate one input call with retroarch_frame_advance).\n"
    "• Built-in MCP server (HTTP 127.0.0.1:55357; nightly builds, `RETROARCH_MCP_TOKEN`): "
    "dynamic surface via retroarch_native_list_tools / retroarch_native_call.\n"
    "Memory spaces: `*_memory` uses the libretro core system memory map (preferred); `*_ram` uses the CHEEVOS "
    "(achievements) space (fallback on 'no memory map defined'). Addresses are not interchangeable across APIs or cores."
)

BUTTON_NAME_LIST = ", ".join(BUTTON_IDS)

_BUTTONS_SCHEMA: dict[str, Any] = {
    "type": "array",
    "items": {"type": "string"},
    "minItems": 1,
    "description": f"RetroPad button names (case-insensitive): {BUTTON_NAME_LIST}.",
}

_PLAYER_SCHEMA: dict[str, Any] = {
    "type": "integer",
    "minimum": 0,
    "maximum": 20,
    "default": 0,
    "description": "0-based player index.",
}

# The input tools can piggyback a GET_FRAME capture on their reply; the
# deployment-wide defaults are environment settings so hosts can opt in
# without every caller passing the flag or size.
_INPUT_CAPTURE_FRAME_ENV = "RETROARCH_INPUT_CAPTURE_FRAME"
_INPUT_CAPTURE_FRAME_ENV_TRUE = frozenset({"1", "true", "yes", "on"})
_INPUT_FRAME_SIZE_ENV = "RETROARCH_INPUT_FRAME_SIZE"

_CAPTURE_FRAME_SCHEMA: dict[str, Any] = {
    "type": "boolean",
    "description": (
        "Also return the current frame (inline PNG) when GET_FRAME succeeds. "
        f"Unset falls back to the {_INPUT_CAPTURE_FRAME_ENV} environment setting "
        "(values 1/true/yes/on enable it; otherwise off)."
    ),
}

_FRAME_SIZE_SCHEMA: dict[str, Any] = {
    "type": "integer",
    "minimum": 64,
    "maximum": 640,
    "description": (
        "The longest side of the captured frame in pixels (64–640); the built-in "
        f"GET_FRAME scales down to fit. Unset falls back to the {_INPUT_FRAME_SIZE_ENV} "
        "environment setting, then to the server's own default (320)."
    ),
}

TOOLS: list[types.Tool] = [
    # ── Connectivity & introspection ────────────────────────────────────────

    types.Tool(
        name="retroarch_ping",
        description="Check NCI connectivity and return the RetroArch version (succeeds even with no content loaded).",
        inputSchema={"type": "object", "properties": {}},
    ),
    types.Tool(
        name="retroarch_probe",
        description=(
            "Concurrently probe NCI UDP, Network Gamepad UDP, and built-in MCP HTTP channels. "
            "Statuses: `open`, `open_unauthorized` (HTTP 401 — missing/invalid RETROARCH_MCP_TOKEN), "
            "`open_error` (other non-2xx HTTP), or `closed`. "
            "Side effect: zeroes the probed player's latched input."
        ),
        inputSchema={
            "type": "object",
            "properties": {
                "player": {
                    "type": "integer",
                    "minimum": 0,
                    "maximum": 20,
                    "default": 0,
                    "description": "Player index whose Network Gamepad port is probed.",
                },
            },
            "additionalProperties": False,
        },
    ),
    types.Tool(
        name="retroarch_get_status",
        description="Return run state (playing/paused), system ID, game basename, and CRC32, or 'No content loaded' at the menu.",
        inputSchema={"type": "object", "properties": {}},
    ),
    types.Tool(
        name="retroarch_get_config",
        description=(
            "Read a whitelisted retroarch.cfg key (non-whitelisted keys error; list varies by build). "
            "Exception: `screenshot_directory` falls back to deriving `<install_root>/screenshots` from sibling path keys."
        ),
        inputSchema={
            "type": "object",
            "required": ["name"],
            "properties": {
                "name": {
                    "type": "string",
                    "minLength": 1,
                    "description": (
                        "Case-sensitive key. Common keys: `savefile_directory`, `savestate_directory`, "
                        "`system_directory`, `cache_directory`, `log_dir`, `runtime_log_directory`, "
                        "`core_assets_directory`, `netplay_nickname`, `video_fullscreen`, `video_vsync`, "
                        "`audio_mute_enable`."
                    ),
                },
            },
            "additionalProperties": False,
        },
    ),

    # ── Memory reads ────────────────────────────────────────────────────────

    types.Tool(
        name="retroarch_read_memory",
        description=(
            "Read bytes from the core system memory map as a hex dump. "
            "Works paused or running; may return fewer bytes across a region boundary."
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
                    "maximum": 4096,
                },
            },
            "additionalProperties": False,
        },
    ),
    types.Tool(
        name="retroarch_read_ram",
        description=(
            "Read bytes from the CHEEVOS address space as a hex dump. "
            "Works paused or running; may return fewer bytes across a region boundary."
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
                    "maximum": 4096,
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
            "DESTRUCTIVE; disables hardcore mode for the session and bypasses mapper/DMA logic. "
            "Awaits and returns the actual written byte count (stops at read-only boundaries)."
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
                    "maxItems": 4096,
                },
            },
            "additionalProperties": False,
        },
    ),
    types.Tool(
        name="retroarch_write_ram",
        description=(
            "Write bytes to the CHEEVOS address space. "
            "DESTRUCTIVE; disables hardcore mode for the session and bypasses mapper/DMA logic. "
            "No ack: cannot detect partial or rejected writes—verify with retroarch_read_ram."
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
                    "maxItems": 4096,
                },
            },
            "additionalProperties": False,
        },
    ),

    # ── Emulator control ───────────────────────────────────────────────────

    types.Tool(
        name="retroarch_pause_toggle",
        description="Toggle between playing and paused (no separate pause/unpause exists). Check retroarch_get_status first to reach a known state.",
        inputSchema={"type": "object", "properties": {}},
    ),
    types.Tool(
        name="retroarch_frame_advance",
        description="Step forward one frame and stay paused. Only works while paused (silently ignored when running). Use save states for long skips.",
        inputSchema={"type": "object", "properties": {}},
    ),
    types.Tool(
        name="retroarch_get_frame",
        description=(
            "Return the running content's current frame screenshot as one inline PNG plus `GET_FRAME <w>x<h>` text; the NCI fallback adds the file path."
        ),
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
        description="Soft-reset the loaded game (reset button, not power cycle; RAM/cart state may persist). Discards unsaved progress; ROM stays loaded.",
        inputSchema={"type": "object", "properties": {}},
    ),
    types.Tool(
        name="retroarch_screenshot",
        description=(
            "Trigger an PNG screenshot and return a capture ID for retroarch_screenshot_result. "
            "IDs live only in an in-memory LRU cache (lost on restart or eviction)."
        ),
        inputSchema={"type": "object", "properties": {}},
    ),
    types.Tool(
        name="retroarch_screenshot_result",
        description=(
            "Fetch PNG image(s) for a capture ID from retroarch_screenshot. "
            "Returns plain text (not an MCP error) with 5 recent IDs if unknown or if no file matched; "
            "on match, returns paths plus PNG image blocks."
        ),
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
        description="Show a single-line OSD notification for ~3s (cosmetic only; new calls replace previous).",
        inputSchema={
            "type": "object",
            "required": ["message"],
            "properties": {
                "message": {
                    "type": "string",
                    "minLength": 1,
                    "description": r"Single-line UTF-8 text (≤80 chars recommended). Newlines (\n/\r) truncate on the wire; `%` and quotes are safe.",
                },
            },
            "additionalProperties": False,
        },
    ),

    # ── Save state ─────────────────────────────────────────────────────────

    types.Tool(
        name="retroarch_save_state_current",
        description=(
            "Save state to the current slot (0–9), overwriting it. Bound to the exact ROM and core version. "
            "No direct save-to-slot exists—use retroarch_state_slot_plus/minus and track the slot client-side."
        ),
        inputSchema={"type": "object", "properties": {}},
    ),
    types.Tool(
        name="retroarch_load_state_current",
        description=(
            "Load state from the current slot (0–9), replacing live state. "
            "Must match ROM and core version; empty slots are silently ignored. "
            "Use retroarch_load_state_slot to avoid moving the slot pointer."
        ),
        inputSchema={"type": "object", "properties": {}},
    ),
    types.Tool(
        name="retroarch_load_state_slot",
        description=(
            "Load state from an explicit slot without changing the current-slot pointer. "
            "Replaces live state; must match ROM and core version. "
            "Awaits a reply (timeout raises), but empty slots still report processed—verify with memory read or screenshot."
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
        description="Increment the current save-slot pointer (+1; typically wraps 9 → 0). New slot is not reported—track client-side or watch the OSD.",
        inputSchema={"type": "object", "properties": {}},
    ),
    types.Tool(
        name="retroarch_state_slot_minus",
        description="Decrement the current save-slot pointer (-1; typically wraps 0 → 9). New slot is not reported—track client-side or watch the OSD.",
        inputSchema={"type": "object", "properties": {}},
    ),

    # ── Game-pad input (Network RetroPad) ──────────────────────────────────

    types.Tool(
        name="retroarch_input_press",
        description=(
            "Latch RetroPad button(s) down until released. Use retroarch_input_tap for simple presses. "
            "PlayStation mapping: b=Cross, a=Circle, y=Square, x=Triangle."
        ),
        inputSchema={
            "type": "object",
            "required": ["buttons"],
            "properties": {
                "buttons": _BUTTONS_SCHEMA,
                "player": _PLAYER_SCHEMA,
                "capture_frame": _CAPTURE_FRAME_SCHEMA,
                "frame_size": _FRAME_SIZE_SCHEMA,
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
            },
            "additionalProperties": False,
        },
    ),
    types.Tool(
        name="retroarch_input_release_all",
        description="Zero all buttons and both analog sticks for a player in one packet (applied next frame).",
        inputSchema={
            "type": "object",
            "properties": {
                "player": _PLAYER_SCHEMA,
                "capture_frame": _CAPTURE_FRAME_SCHEMA,
                "frame_size": _FRAME_SIZE_SCHEMA,
            },
            "additionalProperties": False,
        },
    ),
    types.Tool(
        name="retroarch_input_set_analog",
        description="Set one analog stick's X/Y position (sends two datagrams, applied on consecutive frames).",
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
            },
            "additionalProperties": False,
        },
    ),
    types.Tool(
        name="retroarch_input_tap",
        description=(
            "Press, hold for hold_ms wall-clock time, then release. "
            "RUNNING only—do not use while paused (compose press/frame_advance/release instead)."
        ),
        inputSchema={
            "type": "object",
            "required": ["buttons"],
            "properties": {
                "buttons": _BUTTONS_SCHEMA,
                "hold_ms": {
                    "type": "integer",
                    "minimum": 16,
                    "maximum": 5000,
                    "default": 100,
                    "description": "Wall-clock ms (~6 frames at 60 fps; <50 ms risks missed polls).",
                },
                "player": _PLAYER_SCHEMA,
                "capture_frame": _CAPTURE_FRAME_SCHEMA,
                "frame_size": _FRAME_SIZE_SCHEMA,
            },
            "additionalProperties": False,
        },
    ),

    # ── Built-in MCP server bridge (native HTTP channel) ──────────────────

    types.Tool(
        name="retroarch_native_list_tools",
        description=(
            "List tools and inputSchemas on RetroArch's built-in MCP server (nightly builds). "
            "Call before retroarch_native_call. Fails if disabled/unreachable or on HTTP 401 (RETROARCH_MCP_TOKEN missing/invalid)."
        ),
        inputSchema={"type": "object", "properties": {}},
    ),
    types.Tool(
        name="retroarch_native_call",
        description=(
            "Invoke a tool on RetroArch's built-in MCP server (prefer curated retroarch_* tools when available). "
            "Call retroarch_native_list_tools first. Transport/HTTP 401 errors raise; tool-level failures carry an '[isError]' prefix. "
            "May return inline PNG image blocks."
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
_SCREENSHOT_RESULT_WINDOW_SECONDS = 3.0
_SCREENSHOT_RESULT_MAX_IMAGES = 3
_SCREENSHOT_RESULT_WRITE_WAIT_SECONDS = 5.0
_SCREENSHOT_RESULT_POLL_INTERVAL_SECONDS = 0.25
# The get-frame wrapper's NCI fallback resolves inside a shorter window than
# the standalone result flow's ~5s poll: its caller asked for one frame now.
_GET_FRAME_NCI_WAIT_SECONDS = 3.0


def _screenshot_id_cache_limit() -> int:
    """The capture-ID cache cap, relaxable per deployment through the MCP
    server environment setting RETROARCH_SCREENSHOT_ID_CACHE_LIMIT.
    """
    return int(os.environ.get("RETROARCH_SCREENSHOT_ID_CACHE_LIMIT", str(_SCREENSHOT_ID_CACHE_LIMIT_DEFAULT)))


def _register_screenshot_capture(file_path: str | None = None) -> str:
    """Record a screenshot capture's timestamp under a fresh opaque ID —
    plus the written PNG's path when the built-in MCP server reported one —
    evicting the least-recently-used entry once the cache exceeds its cap."""
    capture_id = uuid.uuid4().hex[:8]
    _SCREENSHOT_ID_CACHE[capture_id] = _ScreenshotCapture(timestamp=time.time(), file_path=file_path)
    while len(_SCREENSHOT_ID_CACHE) > _screenshot_id_cache_limit():
        _SCREENSHOT_ID_CACHE.popitem(last=False)
    return capture_id


def _match_screenshot_files(candidates: list[str], capture_time: float) -> list[tuple[float, str]]:
    """Collect PNG files whose modification time falls within the ±3-second
    window around the capture timestamp, nearest-first, capped at three."""
    matches: list[tuple[float, str]] = []
    for directory in candidates:
        try:
            names = os.listdir(directory)
        except OSError:
            continue
        for name in names:
            if not name.lower().endswith(".png"):
                continue
            path = os.path.join(directory, name)
            try:
                st = os.stat(path)
            except OSError:
                continue
            # A zero-byte file means the PNG write is still in flight — a
            # written PNG is never empty, so skip it and let the poll loop
            # keep waiting rather than returning an empty image.
            if st.st_size == 0:
                continue
            if abs(st.st_mtime - capture_time) <= _SCREENSHOT_RESULT_WINDOW_SECONDS:
                matches.append((st.st_mtime, path))
    matches.sort(key=lambda item: abs(item[0] - capture_time))
    return matches[:_SCREENSHOT_RESULT_MAX_IMAGES]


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
    result: dict[str, Any] | None = None
    try:
        result = await native.call_tool("SCREENSHOT")
    except (OSError, TimeoutError, RuntimeError, ValueError):
        # Any failure of the built-in channel — unreachable, rejected token,
        # HTTP/JSON-RPC error, unexpected reply shape — leaves the NCI path
        # below to still get the shot.
        pass
    if isinstance(result, dict) and not result.get("isError"):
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
        types.ImageContent(type="image", data=base64.b64encode(data).decode("ascii"), mimeType="image/png"),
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
    result: dict[str, Any] | None = None
    arguments: dict[str, Any] | None = {"size": size} if size is not None else None
    try:
        result = await native.call_tool("GET_FRAME", arguments)
    except (OSError, TimeoutError, RuntimeError, ValueError):
        pass
    if isinstance(result, dict) and not result.get("isError"):
        images = [block for block in _native_result_blocks(result) if isinstance(block, types.ImageContent)]
        if images:
            return _get_frame_blocks(base64.b64decode(images[0].data), None)
    capture_id = _register_screenshot_capture()
    await ra.screenshot()
    candidates = await _screenshot_directory_candidates(ra)
    capture_time = _SCREENSHOT_ID_CACHE[capture_id].timestamp
    deadline = time.monotonic() + _GET_FRAME_NCI_WAIT_SECONDS
    matches: list[tuple[float, str]] = []
    while True:
        matches = _match_screenshot_files(candidates, capture_time)
        if matches or time.monotonic() >= deadline:
            break
        await asyncio.sleep(_SCREENSHOT_RESULT_POLL_INTERVAL_SECONDS)
    if not matches:
        raise RuntimeError(
            f"no frame available: the built-in MCP server's GET_FRAME failed and no screenshot file "
            f"appeared within {_GET_FRAME_NCI_WAIT_SECONDS:g}s of capture ID {capture_id}"
        )
    _, path = matches[0]
    with open(path, "rb") as fh:
        return _get_frame_blocks(fh.read(), path)


def _input_frame_size_request(arguments: dict[str, Any]) -> int | None:
    """The longest-side pixel size for the input tool's GET_FRAME capture: the
    per-call `frame_size` argument wins when present, otherwise the deployment
    default comes from RETROARCH_INPUT_FRAME_SIZE. Returns None when neither is
    set so the built-in server applies its own default (320)."""
    requested = arguments.get("frame_size")
    if requested is not None:
        return int(requested)
    raw = os.environ.get(_INPUT_FRAME_SIZE_ENV, "").strip()
    return int(raw) if raw else None


def _input_capture_frame_requested(arguments: dict[str, Any]) -> bool:
    """Whether an input tool should also return the current frame: the
    per-call `capture_frame` argument wins when present, otherwise the
    deployment default comes from RETROARCH_INPUT_CAPTURE_FRAME."""
    requested = arguments.get("capture_frame")
    if requested is not None:
        return bool(requested)
    return os.environ.get(_INPUT_CAPTURE_FRAME_ENV, "").strip().lower() in _INPUT_CAPTURE_FRAME_ENV_TRUE


async def _input_reply(
    text: str,
    arguments: dict[str, Any],
    native: NativeMCPClient,
    ra: RetroArchClient,
) -> list[types.ContentBlock]:
    """An input tool's reply: the action's text, plus the current frame when
    requested. A GET_FRAME miss degrades to the text alone — the input packet
    already went out, so a frame failure must not turn a landed action into
    an error."""
    blocks = _ok(text)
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
                types.ImageContent(type="image", data=base64.b64encode(data).decode("ascii"), mimeType="image/png"),
            ]

    candidates = await _screenshot_directory_candidates(ra)
    matches: list[tuple[float, str]] = []
    deadline = time.monotonic() + _SCREENSHOT_RESULT_WRITE_WAIT_SECONDS
    while True:
        matches = _match_screenshot_files(candidates, capture_time)
        if matches or time.monotonic() >= deadline:
            break
        await asyncio.sleep(_SCREENSHOT_RESULT_POLL_INTERVAL_SECONDS)

    if not matches:
        return _ok(
            "No screenshot file found within ±3s of the capture timestamp — "
            "the PNG write may still be in flight, or no candidate screenshot "
            "directory exists (check RetroArch's Settings → Directory → Screenshots)."
        )

    summary = (
        f"Matched {len(matches)} screenshot file(s) within ±{_SCREENSHOT_RESULT_WINDOW_SECONDS:g}s "
        "of the capture timestamp:\n" + "\n".join(f"  {path}" for _, path in matches)
    )
    blocks: list[types.ContentBlock] = [types.TextContent(type="text", text=summary)]
    for _, path in matches:
        with open(path, "rb") as fh:
            data = fh.read()
        blocks.append(
            types.ImageContent(type="image", data=base64.b64encode(data).decode("ascii"), mimeType="image/png")
        )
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
                player = int(p.get("player", 0))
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
                hex_str = " ".join(f"{b:02X}" for b in data)
                return _ok(f"{_addr_hex(p['address'])} [{len(data)} bytes]:\n{hex_str}")

            case "retroarch_read_ram":
                data = await ra.read_ram(p["address"], p["length"])
                hex_str = " ".join(f"{b:02X}" for b in data)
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
                player = int(p.get("player", 0))
                buttons: list[str] = p["buttons"]
                await pad.press_buttons(buttons, player)
                return await _input_reply(f"Pressed {'+'.join(buttons)} (player {player})", p, native, ra)

            case "retroarch_input_release":
                player = int(p.get("player", 0))
                buttons = p["buttons"]
                await pad.release_buttons(buttons, player)
                return await _input_reply(f"Released {'+'.join(buttons)} (player {player})", p, native, ra)

            case "retroarch_input_release_all":
                player = int(p.get("player", 0))
                await pad.release_all(player)
                return await _input_reply(f"Released all input (player {player})", p, native, ra)

            case "retroarch_input_set_analog":
                player = int(p.get("player", 0))
                await pad.set_analog(p["stick"], p["x"], p["y"], player)
                return await _input_reply(
                    f"Analog {p['stick']} set to ({p['x']}, {p['y']}) (player {player})", p, native, ra
                )

            case "retroarch_input_tap":
                player = int(p.get("player", 0))
                hold_ms = int(p.get("hold_ms", 100))
                buttons = p["buttons"]
                await pad.press_buttons(buttons, player)
                await asyncio.sleep(hold_ms / 1000)
                await pad.release_buttons(buttons, player)
                return await _input_reply(
                    f"Tapped {'+'.join(buttons)} for {hold_ms}ms (player {player})", p, native, ra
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
