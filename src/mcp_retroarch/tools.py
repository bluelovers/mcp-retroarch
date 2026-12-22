from __future__ import annotations

import asyncio
import base64
import datetime
import json
import mcp.types as types
import os
import time
import uuid
from collections import OrderedDict
from mcp.server.lowlevel import Server
from mcp_retroarch.native_mcp import NativeMCPClient
from mcp_retroarch.probe import format_probe_report, probe_all
from mcp_retroarch.retroarch import RetroArchClient
from mcp_retroarch.retropad import BUTTON_IDS, RetropadClient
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
    "• Built-in MCP server (HTTP 127.0.0.1:55357; nightly builds, `RETROARCH_NATIVE_MCP_TOKEN` from OS keychain): "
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
    "description": "0-based player index (port = base + player; requires `network_remote_enable_user_p<N+1>`).",
}

TOOLS: list[types.Tool] = [
    # ── Connectivity & introspection ────────────────────────────────────────

    types.Tool(
        name="retroarch_ping",
        description=(
            "Verify NCI connectivity and return the running RetroArch version. "
            "Call once at session start; succeeds even with no content loaded (follow with retroarch_get_status). "
            "Pure read; times out after ~5s if RetroArch is unreachable. "
            "Returns 'OK — RetroArch VERSION'."
        ),
        inputSchema={"type": "object", "properties": {}},
    ),
    types.Tool(
        name="retroarch_probe",
        description=(
            "Concurrently probe all three RetroArch channels (NCI UDP, Network Gamepad UDP, built-in MCP HTTP) "
            "and report a semantic status per channel: `open`, `open_unauthorized` (HTTP 401 — port open, "
            "missing/invalid RETROARCH_NATIVE_MCP_TOKEN), `open_error` (other non-2xx HTTP status), or `closed`. "
            "Use when calls fail to see which interface is down. "
            "The Gamepad probe sends an undersized datagram that zeroes that player's latched input (no-op if idle). "
            "Bounded by ~5s timeouts. Returns one status block per channel with details."
        ),
        inputSchema={
            "type": "object",
            "properties": {
                "player": {
                    "type": "integer",
                    "minimum": 0,
                    "maximum": 20,
                    "default": 0,
                    "description": "Player index whose Network Gamepad port (base + player) is probed.",
                },
            },
            "additionalProperties": False,
        },
    ),
    types.Tool(
        name="retroarch_get_status",
        description=(
            "Report emulator run state (playing/paused), system ID, game basename, and CRC32. "
            "Call after retroarch_ping, before retroarch_pause_toggle or retroarch_frame_advance, "
            "or to verify fire-and-forget control commands. For static settings use retroarch_get_config. "
            "Pure read. Returns 4 lines ('State:', 'System:', 'Game:', 'CRC32:') or 'No content loaded'."
        ),
        inputSchema={"type": "object", "properties": {}},
    ),
    types.Tool(
        name="retroarch_get_config",
        description=(
            "Read a single whitelisted RetroArch config key via GET_CONFIG_PARAM. "
            "For run state use retroarch_get_status. Pure read; non-whitelisted keys error (varies by build). "
            "Special case: `screenshot_directory` is not whitelisted, so this tries NCI first and falls back to "
            "deriving `<install_root>/screenshots` from sibling path keys. "
            "Returns 'NAME = VALUE' (raw string from retroarch.cfg)."
        ),
        inputSchema={
            "type": "object",
            "required": ["name"],
            "properties": {
                "name": {
                    "type": "string",
                    "minLength": 1,
                    "description": (
                        "Case-sensitive snake_case key from retroarch.cfg. Common keys: "
                        "`savefile_directory`, `savestate_directory`, `system_directory`, `cache_directory`, "
                        "`log_dir`, `runtime_log_directory`, `core_assets_directory`, `netplay_nickname`, "
                        "`video_fullscreen`, `video_vsync`, `audio_mute_enable`, or `screenshot_directory` (fallback)."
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
            "Read bytes via the libretro core system memory map (READ_CORE_MEMORY, preferred) as a hex dump. "
            "Fall back to retroarch_read_ram on 'no memory map defined'. Chunk larger reads in 4096-byte batches. "
            "Pure read; works paused or running. May return fewer bytes at a memory-region boundary. "
            "Returns 'ADDR_HEX [N bytes]:\\nXX ...'."
        ),
        inputSchema={
            "type": "object",
            "required": ["address", "length"],
            "properties": {
                "address": {
                    "type": "integer",
                    "minimum": 0,
                    "description": (
                        "Start address in core system memory map (not CHEEVOS), e.g. SNES WRAM 0x7E0000, "
                        "GBA EWRAM 0x02000000, Genesis 68K RAM 0xFF0000."
                    ),
                },
                "length": {
                    "type": "integer",
                    "minimum": 1,
                    "maximum": 4096,
                    "description": "Bytes to read (NCI single-datagram cap; may return fewer across region boundaries).",
                },
            },
            "additionalProperties": False,
        },
    ),
    types.Tool(
        name="retroarch_read_ram",
        description=(
            "Read bytes via the CHEEVOS address space (READ_CORE_RAM) as a hex dump. "
            "Fallback when retroarch_read_memory returns 'no memory map defined'. "
            "Pure read; works paused or running. May return fewer bytes at a memory-region boundary. "
            "Returns 'ADDR_HEX [N bytes, CHEEVOS]:\\nXX ...'."
        ),
        inputSchema={
            "type": "object",
            "required": ["address", "length"],
            "properties": {
                "address": {
                    "type": "integer",
                    "minimum": 0,
                    "description": (
                        "Start address in CHEEVOS space (not system bus), e.g. SNES WRAM starts at 0x000000 "
                        "instead of 0x7E0000."
                    ),
                },
                "length": {
                    "type": "integer",
                    "minimum": 1,
                    "maximum": 4096,
                    "description": "Bytes to read (NCI single-datagram cap; may return fewer across region boundaries).",
                },
            },
            "additionalProperties": False,
        },
    ),

    # ── Memory writes ───────────────────────────────────────────────────────

    types.Tool(
        name="retroarch_write_memory",
        description=(
            "Write bytes via the libretro core system memory map (WRITE_CORE_MEMORY, preferred). "
            "Fall back to retroarch_write_ram on 'no memory map defined'. "
            "DESTRUCTIVE (no undo; save state first), disables hardcore mode for the session, and bypasses mapper/DMA logic. "
            "Awaits and returns the actual written byte count (may stop short at a read-only region). "
            "Returns 'Wrote N bytes → ADDR_HEX'."
        ),
        inputSchema={
            "type": "object",
            "required": ["address", "bytes"],
            "properties": {
                "address": {
                    "type": "integer",
                    "minimum": 0,
                    "description": "Start address in core system memory map (not CHEEVOS).",
                },
                "bytes": {
                    "type": "array",
                    "items": {"type": "integer", "minimum": 0, "maximum": 255},
                    "minItems": 1,
                    "maxItems": 4096,
                    "description": "Sequential byte values to write (stops at any read-only region boundary).",
                },
            },
            "additionalProperties": False,
        },
    ),
    types.Tool(
        name="retroarch_write_ram",
        description=(
            "Write bytes via the CHEEVOS address space (WRITE_CORE_RAM). "
            "Fallback when retroarch_write_memory returns 'no memory map defined'. "
            "DESTRUCTIVE (no undo; save state first), disables hardcore mode for the session, and bypasses mapper/DMA logic. "
            "Fire-and-forget (no ack): cannot detect partial or rejected writes—verify with retroarch_read_ram. "
            "Returns 'Wrote N bytes → ADDR_HEX (CHEEVOS, no ack)'."
        ),
        inputSchema={
            "type": "object",
            "required": ["address", "bytes"],
            "properties": {
                "address": {
                    "type": "integer",
                    "minimum": 0,
                    "description": "Start address in CHEEVOS space (not system bus; see retroarch_read_ram).",
                },
                "bytes": {
                    "type": "array",
                    "items": {"type": "integer", "minimum": 0, "maximum": 255},
                    "minItems": 1,
                    "maxItems": 4096,
                    "description": "Sequential byte values to write.",
                },
            },
            "additionalProperties": False,
        },
    ),

    # ── Emulator control ───────────────────────────────────────────────────

    types.Tool(
        name="retroarch_pause_toggle",
        description=(
            "Toggle RetroArch between playing and paused (NCI has no separate pause/unpause commands). "
            "Check retroarch_get_status first to reach a known state, and before retroarch_frame_advance. "
            "Fire-and-forget. Returns 'Pause toggled'."
        ),
        inputSchema={"type": "object", "properties": {}},
    ),
    types.Tool(
        name="retroarch_frame_advance",
        description=(
            "Advance emulation by one frame and remain paused. "
            "Only works while paused—silently ignored when running (check retroarch_get_status first). "
            "For long skips, load a save state instead (~1 UDP send per frame). "
            "Fire-and-forget; verify via screenshot or memory read. Returns 'Advanced one frame'."
        ),
        inputSchema={"type": "object", "properties": {}},
    ),
    types.Tool(
        name="retroarch_reset",
        description=(
            "Soft-reset the loaded game (console reset button, not a power cycle; RAM/cart state may persist). "
            "DESTRUCTIVE to unsaved progress; ROM stays loaded. Use retroarch_load_state_* to return to a bookmark. "
            "Fire-and-forget. Returns 'Game reset'."
        ),
        inputSchema={"type": "object", "properties": {}},
    ),
    types.Tool(
        name="retroarch_screenshot",
        description=(
            "Trigger an asynchronous PNG screenshot via NCI SCREENSHOT and return a capture ID immediately. "
            "Pass the ID to retroarch_screenshot_result to fetch the image(s). "
            "IDs are kept in an in-memory LRU cache (default 50; RETROARCH_SCREENSHOT_ID_CACHE_LIMIT). "
            "Fire-and-forget. Returns text containing the capture ID."
        ),
        inputSchema={"type": "object", "properties": {}},
    ),
    types.Tool(
        name="retroarch_screenshot_result",
        description=(
            "Fetch PNG screenshot(s) for a capture ID from retroarch_screenshot. "
            "Reads local screenshot directories derived from sibling path keys, matching PNGs modified within "
            "±3s of capture time (polls up to ~5s; returns up to 3 nearest images). Updates LRU recency; no emulator side effects. "
            "Returns plain text (not an MCP error) listing the 5 most recent IDs if unknown or stating no file matched; "
            "on match, returns a path summary followed by PNG image block(s)."
        ),
        inputSchema={
            "type": "object",
            "required": ["id"],
            "properties": {
                "id": {
                    "type": "string",
                    "description": "Capture ID returned by retroarch_screenshot.",
                },
            },
            "additionalProperties": False,
        },
    ),
    types.Tool(
        name="retroarch_show_message",
        description=(
            "Show a single-line OSD notification in the RetroArch window for ~3s (cosmetic only; no game-state effect). "
            "Calls replace rather than queue. Fire-and-forget. Returns 'Showed: MESSAGE'."
        ),
        inputSchema={
            "type": "object",
            "required": ["message"],
            "properties": {
                "message": {
                    "type": "string",
                    "minLength": 1,
                    "description": (
                        r"Single-line UTF-8 text (recommended ≤80 chars). Newlines (\n/\r) truncate the message "
                        "on the wire; `%` and quotes are safe."
                    ),
                },
            },
            "additionalProperties": False,
        },
    ),

    # ── Save state ─────────────────────────────────────────────────────────

    types.Tool(
        name="retroarch_save_state_current",
        description=(
            "Save emulator state to the currently-selected slot (0–9). "
            "DESTRUCTIVE to that slot (no backup). Stored in `savestate_directory`; bound to the exact ROM and core version. "
            "NCI cannot set or query the slot directly—walk there with retroarch_state_slot_plus/minus and track client-side. "
            "Fire-and-forget. Returns 'Saved to current slot'."
        ),
        inputSchema={"type": "object", "properties": {}},
    ),
    types.Tool(
        name="retroarch_load_state_current",
        description=(
            "Load emulator state from the currently-selected slot (0–9). "
            "DESTRUCTIVE to live state; must match ROM and core version. Silently ignored if the slot is empty. "
            "Use retroarch_load_state_slot to load by number without moving the current-slot pointer. "
            "Fire-and-forget. Returns 'Loaded from current slot'."
        ),
        inputSchema={"type": "object", "properties": {}},
    ),
    types.Tool(
        name="retroarch_load_state_slot",
        description=(
            "Load emulator state from an explicit slot number without changing the current-slot pointer "
            "(no save_state_slot equivalent exists). DESTRUCTIVE to live state; must match ROM and core version. "
            "Unlike sibling state commands, awaits a reply (UDP timeout raises); empty slots still report processed, "
            "so verify via memory read or screenshot. Returns 'Loaded from slot N'."
        ),
        inputSchema={
            "type": "object",
            "required": ["slot"],
            "properties": {
                "slot": {
                    "type": "integer",
                    "minimum": 0,
                    "description": "Slot number (standard range 0–9; out-of-range slots silently no-op). Does not change the current slot.",
                },
            },
            "additionalProperties": False,
        },
    ),
    types.Tool(
        name="retroarch_state_slot_plus",
        description=(
            "Increment the current save-slot pointer (+1; typically wraps 9 → 0). "
            "Only affects future save_state_current/load_state_current calls; NCI cannot report the new slot, "
            "so track client-side or observe the OSD. Fire-and-forget. Returns 'Incremented current slot'."
        ),
        inputSchema={"type": "object", "properties": {}},
    ),
    types.Tool(
        name="retroarch_state_slot_minus",
        description=(
            "Decrement the current save-slot pointer (-1; typically wraps 0 → 9). "
            "Counterpart to retroarch_state_slot_plus; track client-side or observe the OSD. "
            "Fire-and-forget. Returns 'Decremented current slot'."
        ),
        inputSchema={"type": "object", "properties": {}},
    ),

    # ── Game-pad input (Network RetroPad) ──────────────────────────────────

    types.Tool(
        name="retroarch_input_press",
        description=(
            "Latch one or more RetroPad buttons down for a player. "
            "Use retroarch_input_tap for simple presses; for frame-accurate input, pause and alternate one input call "
            "with retroarch_frame_advance. Multiple buttons apply one per consecutive frame and remain held until released. "
            "PlayStation mapping: b=Cross, a=Circle, y=Square, x=Triangle. "
            "Fire-and-forget UDP. Returns 'Pressed BUTTONS (player N)'."
        ),
        inputSchema={
            "type": "object",
            "required": ["buttons"],
            "properties": {
                "buttons": _BUTTONS_SCHEMA,
                "player": _PLAYER_SCHEMA,
            },
            "additionalProperties": False,
        },
    ),
    types.Tool(
        name="retroarch_input_release",
        description=(
            "Release one or more latched RetroPad buttons for a player (harmless if not pressed). "
            "Fire-and-forget UDP. Returns 'Released BUTTONS (player N)'."
        ),
        inputSchema={
            "type": "object",
            "required": ["buttons"],
            "properties": {
                "buttons": _BUTTONS_SCHEMA,
                "player": _PLAYER_SCHEMA,
            },
            "additionalProperties": False,
        },
    ),
    types.Tool(
        name="retroarch_input_release_all",
        description=(
            "Zero all buttons and both analog sticks for a player in one datagram (applied next frame; "
            "faster than releasing buttons individually). Use at script start/end or for recovery. "
            "Sends a deliberately undersized UDP packet triggering RetroArch's documented input-reset behavior. "
            "Fire-and-forget UDP. Returns 'Released all input (player N)'."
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
        name="retroarch_input_set_analog",
        description=(
            "Set one analog stick's X/Y position (latches until changed; recenter with (0, 0) or retroarch_input_release_all). "
            "Sends two datagrams (X then Y) applied on consecutive frames. "
            "Fire-and-forget UDP. Returns 'Analog STICK set to (X, Y) (player N)'."
        ),
        inputSchema={
            "type": "object",
            "required": ["stick", "x", "y"],
            "properties": {
                "stick": {
                    "type": "string",
                    "enum": ["left", "right"],
                    "description": "Analog stick to set.",
                },
                "x": {
                    "type": "integer",
                    "minimum": -32768,
                    "maximum": 32767,
                    "description": "Horizontal axis: -32768=left, 0=center, 32767=right.",
                },
                "y": {
                    "type": "integer",
                    "minimum": -32768,
                    "maximum": 32767,
                    "description": "Vertical axis: -32768=up, 0=center, 32767=down.",
                },
                "player": _PLAYER_SCHEMA,
            },
            "additionalProperties": False,
        },
    ),
    types.Tool(
        name="retroarch_input_tap",
        description=(
            "Press buttons, hold for hold_ms of wall-clock time, then release—for normal play while RUNNING. "
            "Do not use while paused (compose press/frame_advance/release instead). "
            "Multi-button chords apply one per frame, so all buttons are held only after the first N-1 frames. "
            "Fire-and-forget UDP. Returns 'Tapped BUTTONS for HOLDms (player N)'."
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
                    "description": "Wall-clock hold in ms (~6 frames at 60 fps; <50 ms risks missed polls).",
                },
                "player": _PLAYER_SCHEMA,
            },
            "additionalProperties": False,
        },
    ),

    # ── Built-in MCP server bridge (native HTTP channel) ──────────────────

    types.Tool(
        name="retroarch_native_list_tools",
        description=(
            "List tools and inputSchemas exposed by RetroArch's built-in MCP server (nightly builds, ~32 tools). "
            "Call before retroarch_native_call. Pure read; fails if disabled/unreachable or on HTTP 401 "
            "(missing/invalid RETROARCH_NATIVE_MCP_TOKEN). Returns each tool's name, description, and JSON inputSchema."
        ),
        inputSchema={"type": "object", "properties": {}},
    ),
    types.Tool(
        name="retroarch_native_call",
        description=(
            "Invoke a tool on RetroArch's built-in MCP server by exact name, forwarding arguments verbatim. "
            "Call retroarch_native_list_tools first; prefer curated retroarch_* tools when available. "
            "Transport/HTTP 401 errors raise; tool-level failures return with an '[isError]' prefix. "
            "Returns text and/or image blocks (e.g. inline PNGs)."
        ),
        inputSchema={
            "type": "object",
            "required": ["name"],
            "properties": {
                "name": {
                    "type": "string",
                    "minLength": 1,
                    "description": "Exact case-sensitive tool name from retroarch_native_list_tools (e.g. 'GET_STATUS').",
                },
                "arguments": {
                    "type": "object",
                    "description": "Arguments matching the tool's inputSchema (omit if none).",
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


# The NCI's SCREENSHOT command is fire-and-forget and carries no identifier,
# and RetroArch's filename timestamp only has second resolution — so the
# server records the capture moment itself under an opaque ID. Multiple
# captures can land in the same second; the ID is what ties one caller's
# request to its own moment. LRU-style: bounded to the most recent entries
# (default 50), a successful lookup refreshes an entry's recency, and the
# cap is relaxable through the MCP server environment setting
# RETROARCH_SCREENSHOT_ID_CACHE_LIMIT.
_SCREENSHOT_ID_CACHE: OrderedDict[str, float] = OrderedDict()

_SCREENSHOT_ID_CACHE_LIMIT_DEFAULT = 50
_SCREENSHOT_ID_RECENT_LIST_LIMIT = 5
_SCREENSHOT_RESULT_WINDOW_SECONDS = 3.0
_SCREENSHOT_RESULT_MAX_IMAGES = 3
_SCREENSHOT_RESULT_WRITE_WAIT_SECONDS = 5.0
_SCREENSHOT_RESULT_POLL_INTERVAL_SECONDS = 0.25


def _screenshot_id_cache_limit() -> int:
    """The capture-ID cache cap, relaxable per deployment through the MCP
    server environment setting RETROARCH_SCREENSHOT_ID_CACHE_LIMIT.
    """
    return int(os.environ.get("RETROARCH_SCREENSHOT_ID_CACHE_LIMIT", str(_SCREENSHOT_ID_CACHE_LIMIT_DEFAULT)))


def _register_screenshot_capture() -> str:
    """Record a screenshot capture's timestamp under a fresh opaque ID,
    evicting the least-recently-used entry once the cache exceeds its cap."""
    capture_id = uuid.uuid4().hex[:8]
    _SCREENSHOT_ID_CACHE[capture_id] = time.time()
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


async def _screenshot_result_response(ra: RetroArchClient, capture_id: str) -> list[types.ContentBlock]:
    """Resolve a capture ID to the screenshot image(s) it refers to: look up
    the cached capture timestamp, then match freshly-written PNG files."""
    if capture_id not in _SCREENSHOT_ID_CACHE:
        # Surface only the five most recent captures (with their moments) so
        # the caller can retry with a live ID without dumping the whole cache.
        recent = list(_SCREENSHOT_ID_CACHE.items())[-_SCREENSHOT_ID_RECENT_LIST_LIMIT:]
        known = ", ".join(
            f"{cid} ({datetime.datetime.fromtimestamp(ts).isoformat(sep=' ', timespec='milliseconds')})"
            for cid, ts in recent
        ) or "(none — no screenshot captured yet)"
        return _ok(f"Unknown screenshot capture ID '{capture_id}' — five most recent: {known}")
    # LRU: a successful lookup refreshes the entry's recency.
    _SCREENSHOT_ID_CACHE.move_to_end(capture_id)
    capture_time = _SCREENSHOT_ID_CACHE[capture_id]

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

            case "retroarch_reset":
                await ra.reset()
                return _ok("Game reset")

            case "retroarch_screenshot":
                capture_id = _register_screenshot_capture()
                await ra.screenshot()
                return _ok(
                    f"Screenshot capture requested — ID: {capture_id}. "
                    "Call retroarch_screenshot_result with this ID to retrieve the image(s)."
                )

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
                return _ok(f"Pressed {'+'.join(buttons)} (player {player})")

            case "retroarch_input_release":
                player = int(p.get("player", 0))
                buttons = p["buttons"]
                await pad.release_buttons(buttons, player)
                return _ok(f"Released {'+'.join(buttons)} (player {player})")

            case "retroarch_input_release_all":
                player = int(p.get("player", 0))
                await pad.release_all(player)
                return _ok(f"Released all input (player {player})")

            case "retroarch_input_set_analog":
                player = int(p.get("player", 0))
                await pad.set_analog(p["stick"], p["x"], p["y"], player)
                return _ok(f"Analog {p['stick']} set to ({p['x']}, {p['y']}) (player {player})")

            case "retroarch_input_tap":
                player = int(p.get("player", 0))
                hold_ms = int(p.get("hold_ms", 100))
                buttons = p["buttons"]
                await pad.press_buttons(buttons, player)
                await asyncio.sleep(hold_ms / 1000)
                await pad.release_buttons(buttons, player)
                return _ok(f"Tapped {'+'.join(buttons)} for {hold_ms}ms (player {player})")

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
