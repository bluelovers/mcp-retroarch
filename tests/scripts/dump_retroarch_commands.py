# Dump the NCI (Network Control Interface) command surface into tests/cache/.
#
# NCI is a fixed text protocol — RetroArch exposes no enumeration endpoint —
# so this list is curated from RetroArchClient's methods in
# src/mcp_retroarch/client/retroarch.py rather than fetched live. It is the
# raw UDP command layer; the MCP-facing tool definitions (with JSON schemas)
# live in src/mcp_retroarch/tools.py.

import json
from pathlib import Path

CACHE_PATH = Path(__file__).resolve().parents[1] / "cache" / "retroarch_nci_commands.json"

# One entry per NCI command RetroArchClient speaks. "arguments" shows the
# wire shape after the command name; "reply" shows the documented response
# shape ("none" = fire-and-forget, no reply expected).
NCI_COMMANDS = [
    {
        "name": "VERSION",
        "arguments": "",
        "description": "RetroArch version string.",
        "reply": "bare version string — the only command whose reply carries no command-name echo",
    },
    {
        "name": "GET_STATUS",
        "arguments": "",
        "description": "Emulator run state.",
        "reply": "GET_STATUS PLAYING|PAUSED|CONTENTLESS [system,game,crc32=XXXXXXXX]",
    },
    {
        "name": "READ_CORE_MEMORY",
        "arguments": "0xADDR LENGTH (LENGTH <= 4096)",
        "description": "Memory read via libretro's system memory map (preferred).",
        "reply": "READ_CORE_MEMORY 0xADDR b1 b2 ... or READ_CORE_MEMORY 0xADDR -1 <error>",
    },
    {
        "name": "READ_CORE_RAM",
        "arguments": "0xADDR LENGTH (LENGTH <= 4096)",
        "description": "Memory read via the achievements (CHEEVOS) address space.",
        "reply": "READ_CORE_RAM 0xADDR b1 b2 ... or READ_CORE_RAM 0xADDR -1 <error>",
    },
    {
        "name": "WRITE_CORE_MEMORY",
        "arguments": "0xADDR HEXBYTES... (<= 4096 bytes)",
        "description": "Memory write via libretro's system memory map (preferred).",
        "reply": "WRITE_CORE_MEMORY 0xADDR <count> or 0xADDR -1 <error>",
    },
    {
        "name": "WRITE_CORE_RAM",
        "arguments": "0xADDR HEXBYTES... (<= 4096 bytes)",
        "description": "Memory write via the CHEEVOS address space — no ack, verify with READ_CORE_RAM.",
        "reply": "none (fire-and-forget)",
    },
    {
        "name": "PAUSE_TOGGLE",
        "arguments": "",
        "description": "Toggle between playing and paused.",
        "reply": "none (fire-and-forget)",
    },
    {
        "name": "FRAMEADVANCE",
        "arguments": "",
        "description": "Advance one emulated frame while paused.",
        "reply": "none (fire-and-forget)",
    },
    {
        "name": "RESET",
        "arguments": "",
        "description": "Soft-reset the loaded game.",
        "reply": "none (fire-and-forget)",
    },
    {
        "name": "SCREENSHOT",
        "arguments": "",
        "description": "Capture a PNG screenshot to the screenshots directory.",
        "reply": "none (fire-and-forget)",
    },
    {
        "name": "SHOW_MSG",
        "arguments": "MESSAGE",
        "description": "Show an on-screen message.",
        "reply": "none (fire-and-forget)",
    },
    {
        "name": "SAVE_STATE",
        "arguments": "",
        "description": "Save state to the currently-selected slot; there is no save-to-slot-N command — walk the slot pointer first.",
        "reply": "none (fire-and-forget)",
    },
    {
        "name": "LOAD_STATE",
        "arguments": "",
        "description": "Load state from the currently-selected slot.",
        "reply": "none (fire-and-forget)",
    },
    {
        "name": "LOAD_STATE_SLOT",
        "arguments": "SLOT",
        "description": "Load state from an explicit slot without moving the slot pointer.",
        "reply": "echoes the command",
    },
    {
        "name": "STATE_SLOT_PLUS",
        "arguments": "",
        "description": "Move the current save-state slot pointer up.",
        "reply": "none (fire-and-forget)",
    },
    {
        "name": "STATE_SLOT_MINUS",
        "arguments": "",
        "description": "Move the current save-state slot pointer down.",
        "reply": "none (fire-and-forget)",
    },
    {
        "name": "GET_CONFIG_PARAM",
        "arguments": "NAME",
        "description": "Query a whitelisted RetroArch config value by name.",
        "reply": "GET_CONFIG_PARAM <name> <value>",
    },
    {
        "name": "OPTION",
        "arguments": "show [option] | set <option> on|off|<decibels>",
        "description": "Frontend options (pause, volume, …) read where their state lives now; set puts one in a state.",
        "reply": "OPTION <name> <value> rows, tab separated, or OPTION ERROR <reason>",
    },
    {
        "name": "CORE_OPTION",
        "arguments": "show [key] | set <key> <value>",
        "description": "The running core's own options; needs content running, without it CORE_OPTION ERROR no core is running.",
        "reply": "CORE_OPTION <key> <value> <description> [| values] rows, tab separated, or CORE_OPTION ERROR <reason>",
    },
    {
        "name": "INPUT",
        "arguments": "set <player> <control> <value> | release [player] | show [player]",
        "description": "Hold or release RetroPad buttons/axes for a player over their own controller, or read what is held.",
        "reply": "<player>\\t<buttons>\\t<axes> — none for an empty field, axes as name=value tokens — or INPUT ERROR <reason>",
    },
    {
        "name": "PRESS",
        "arguments": "<player> <control>[+<control>...] <frames> [until <condition>]",
        "description": "Hold the controls, run that many frames, let go; until runs on until the condition holds.",
        "reply": "echoes the command, plus WATCH lines where any watch is set, or PRESS ERROR <reason>",
    },
    {
        "name": "MENU",
        "arguments": "show [from N] | open | close | select <index> | up | down | left | right | a [index] | b | type <text>",
        "description": "RetroArch's own menu — cursor moves, entry actions and whole-line keyboard text; destructive (Quit, Close Content, Delete).",
        "reply": "MENU <title>, PATH <path>, <index>\\t<label>\\t<value> rows, SELECTED n, COUNT n — CLOSED when shut — or MENU ERROR <reason>",
    },
]


def dump_retroarch_commands() -> None:
    CACHE_PATH.parent.mkdir(parents=True, exist_ok=True)
    CACHE_PATH.write_text(
        json.dumps(
            {
                "protocol": "NCI — text UDP, one command per datagram, responses echo the command name (VERSION excepted)",
                "default_port": 55355,
                "commands": NCI_COMMANDS,
            },
            indent=2,
            ensure_ascii=False,
        )
        + "\n",
        encoding="utf-8",
    )
    print(f"wrote {len(NCI_COMMANDS)} NCI commands to {CACHE_PATH}")


if __name__ == "__main__":
    dump_retroarch_commands()