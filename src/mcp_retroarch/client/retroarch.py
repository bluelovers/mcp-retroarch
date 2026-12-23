# RetroArch Network Control Interface (NCI) client
# ─────────────────────────────────────────────────
# Wire format (text-based UDP):
#   Send:    "COMMAND arg1 arg2 ...\n" as a single UDP datagram
#   Receive: One UDP datagram per response, plain text. Most responses echo
#            the command name as a prefix (e.g. "READ_CORE_MEMORY 0x1000 ab cd ef").
#            VERSION is the only one with no echo — the response is just the
#            version string itself.
#
# Default port: 55355 (UDP). Enable in retroarch.cfg with:
#   network_cmd_enable = "true"
#   network_cmd_port = "55355"
# (Or via Settings > Network > Network Commands.)
#
# Concurrency model: this client serializes — exactly one query in flight at
# a time. UDP responses don't carry request IDs, and matching by command-name
# echo is fragile (VERSION doesn't echo at all, two reads to different
# addresses look indistinguishable to a naive matcher). Serial keeps the
# implementation honest and small. Loopback latency makes this fine.

import asyncio
import re
from dataclasses import dataclass
from typing import Literal

from mcp_retroarch.shared.config.settings import (
    DEFAULT_CLIENT_TIMEOUT_SECONDS,
    DEFAULT_NCI_PORT,
    DEFAULT_RETROARCH_HOST,
)
from mcp_retroarch.shared.protocol.memory import (
    format_memory_command,
    format_memory_hex_bytes,
    validate_memory_read_length,
    validate_memory_write_size,
)
from mcp_retroarch.shared.protocol.options import parse_option_values


@dataclass
class EmuStatus:
    state: Literal["playing", "paused", "contentless"]
    system: str | None = None
    game: str | None = None
    crc32: str | None = None


@dataclass
class CoreOption:
    """One row of `CORE_OPTION show`: a running core's option and what it takes.

    `values` only appears when the option was asked for by key, so it stays
    empty for the listing form.
    """

    key: str
    value: str
    description: str = ""
    values: tuple[str, ...] = ()

    @classmethod
    def from_row(cls, row: list[str]) -> "CoreOption | None":
        """Build from a tab-split reply row; a row without key+value carries no option."""
        if len(row) < 2:
            return None
        return cls(
            key=row[0],
            value=row[1],
            description=row[2] if len(row) > 2 else "",
            values=parse_option_values(row[3]) if len(row) > 3 else (),
        )


# The MENU action set — shared with the built-in MCP client's `menu()`.
MenuAction = Literal["show", "open", "close", "select", "up", "down", "left", "right", "a", "b", "type"]


@dataclass
class InputHeld:
    """One `INPUT` row: what a player's controller holds right now.

    `buttons` are the controls held; `axes` keep the wire's `name=value`
    tokens. Both fields read `none` on the wire and arrive empty here.
    """

    player: str
    buttons: tuple[str, ...]
    axes: tuple[str, ...]


@dataclass
class MenuEntry:
    """One `MENU` row: an entry's index, label and value — `...` opens a list,
    `checked` is the current choice, empty when the entry is a plain action."""

    index: str
    label: str
    value: str = ""


@dataclass
class MenuView:
    """What `MENU` answers after an action: where the menu stands and what it shows.

    A closed menu is `closed` with nothing else set; a menu waiting on text
    carries `keyboard`, one waiting on a confirmation carries `message`.
    `more`/`next` page a cut-short list — they come from the MCP tool's
    structuredContent; the line reply just stops at its last entry.
    """

    closed: bool = False
    title: str = ""
    path: str | None = None
    entries: tuple[MenuEntry, ...] = ()
    selected: int | None = None
    count: int | None = None
    keyboard: str | None = None
    message: str | None = None
    more: bool = False
    next: int | None = None


class _RetroArchProtocol(asyncio.DatagramProtocol):
    """asyncio DatagramProtocol that forwards each received datagram to a Future."""

    def __init__(self) -> None:
        self._transport: asyncio.DatagramTransport | None = None
        self._response_future: asyncio.Future[bytes] | None = None

    def connection_made(self, transport: asyncio.BaseTransport) -> None:
        self._transport = transport  # type: ignore[assignment]

    def datagram_received(self, data: bytes, addr: tuple[str, int]) -> None:
        fut = self._response_future
        if fut is None or fut.done():
            return  # unsolicited or late reply — drop
        self._response_future = None
        fut.set_result(data)

    def error_received(self, exc: Exception) -> None:
        fut = self._response_future
        if fut is not None and not fut.done():
            self._response_future = None
            fut.set_exception(exc)

    def connection_lost(self, exc: Exception | None) -> None:
        fut = self._response_future
        if fut is not None and not fut.done():
            self._response_future = None
            fut.set_exception(exc or ConnectionResetError("UDP transport closed"))


class RetroArchClient:
    """Async UDP client for RetroArch's Network Control Interface (NCI)."""

    def __init__(
        self,
        host: str = DEFAULT_RETROARCH_HOST,
        port: int = DEFAULT_NCI_PORT,
        timeout: float = DEFAULT_CLIENT_TIMEOUT_SECONDS,
    ) -> None:
        self.host = host
        self.port = port
        self.timeout = timeout
        self._transport: asyncio.DatagramTransport | None = None
        self._protocol: _RetroArchProtocol | None = None
        self._lock = asyncio.Lock()

    def describe_target(self) -> str:
        return f"udp {self.host}:{self.port}"

    async def connect(self) -> None:
        """Open a UDP endpoint. Idempotent."""
        if self._transport is not None:
            return
        loop = asyncio.get_running_loop()
        transport, protocol = await loop.create_datagram_endpoint(
            _RetroArchProtocol,
            remote_addr=(self.host, self.port),
        )
        self._transport = transport  # type: ignore[assignment]
        self._protocol = protocol  # type: ignore[assignment]

    def disconnect(self) -> None:
        if self._transport is not None:
            self._transport.close()
            self._transport = None
            self._protocol = None

    async def send(self, command: str) -> None:
        """Fire-and-forget send. Use for hotkey-style commands (PAUSE_TOGGLE, etc.)."""
        if self._transport is None:
            await self.connect()
        self._transport.sendto(command.encode())  # type: ignore[union-attr]

    async def query(self, command: str) -> bytes:
        """Send and await one UDP response.

        Serial: acquires a lock so only one query is in flight at a time.
        Times out per self.timeout.
        """
        if self._transport is None:
            await self.connect()
        async with self._lock:
            loop = asyncio.get_running_loop()
            fut: asyncio.Future[bytes] = loop.create_future()
            self._protocol._response_future = fut  # type: ignore[union-attr]
            self._transport.sendto(command.encode())  # type: ignore[union-attr]
            try:
                return await asyncio.wait_for(fut, timeout=self.timeout)
            except asyncio.TimeoutError:
                self._protocol._response_future = None  # type: ignore[union-attr]
                cmd_name = command.split()[0]
                raise TimeoutError(
                    f'RetroArch query "{cmd_name}" timed out after {self.timeout}s '
                    f"— is RetroArch running with Network Commands enabled?"
                ) from None

    # ── High-level commands ────────────────────────────────────────────────

    async def get_version(self) -> str:
        r = await self.query("VERSION")
        return r.decode().strip()

    async def get_status(self) -> EmuStatus:
        r = (await self.query("GET_STATUS")).decode().strip()
        # "GET_STATUS PAUSED system_id,game_basename,crc32=XXXXXXXX"
        # "GET_STATUS PLAYING ..."
        # "GET_STATUS CONTENTLESS"
        m = re.match(r"^GET_STATUS\s+(\w+)(?:\s+([^,]+),(.+?)(?:,crc32=([0-9a-fA-F]+))?)?$", r)
        if not m:
            raise ValueError(f"unexpected GET_STATUS reply: {r}")
        state = m.group(1).lower()
        if state == "contentless":
            return EmuStatus(state="contentless")
        if state not in ("playing", "paused"):
            raise ValueError(f"unexpected emulator state: {state}")
        return EmuStatus(
            state=state,  # type: ignore[arg-type]
            system=m.group(2) or "(unknown)",
            game=m.group(3) or "(unknown)",
            crc32=m.group(4),
        )

    async def read_memory(self, addr: int, length: int) -> bytes:
        """Memory read via libretro's system memory map (preferred)."""
        return await self._read_memory_space("READ_CORE_MEMORY", addr, length)

    async def read_ram(self, addr: int, length: int) -> bytes:
        """Memory read via the achievements (CHEEVOS) address space."""
        return await self._read_memory_space("READ_CORE_RAM", addr, length)

    async def _read_memory_space(self, command: str, addr: int, length: int) -> bytes:
        validate_memory_read_length(length)
        r = (await self.query(format_memory_command(command, addr, length))).decode().strip()
        return _parse_memory_reply(r, command, length)

    async def write_memory(self, addr: int, data: bytes | list[int]) -> int:
        """Memory write via libretro's system memory map (preferred)."""
        validate_memory_write_size(len(data))
        hex_bytes = format_memory_hex_bytes(data)
        r = (await self.query(format_memory_command("WRITE_CORE_MEMORY", addr, hex_bytes))).decode().strip()
        # "WRITE_CORE_MEMORY <addr> <bytes_written>" or "<addr> -1 <error>"
        m = re.match(r"^WRITE_CORE_MEMORY\s+\S+\s+(-?\d+)(?:\s+(.+))?$", r)
        if not m:
            raise ValueError(f"unexpected WRITE_CORE_MEMORY reply: {r}")
        n = int(m.group(1))
        if n < 0:
            raise RuntimeError(f"WRITE_CORE_MEMORY failed: {m.group(2) or '(no error message)'}")
        return n

    async def write_ram(self, addr: int, data: bytes | list[int]) -> None:
        """Memory write via CHEEVOS address space. No reply — fire-and-forget."""
        validate_memory_write_size(len(data))
        hex_bytes = format_memory_hex_bytes(data)
        await self.send(format_memory_command("WRITE_CORE_RAM", addr, hex_bytes))

    # ── Emulator control (all fire-and-forget) ─────────────────────────────

    async def pause_toggle(self) -> None:
        await self.send("PAUSE_TOGGLE")

    async def frame_advance(self) -> None:
        await self.send("FRAMEADVANCE")

    async def reset(self) -> None:
        await self.send("RESET")

    async def screenshot(self) -> None:
        await self.send("SCREENSHOT")

    async def show_message(self, msg: str) -> None:
        await self.send(f"SHOW_MSG {msg}")

    # ── Save state ─────────────────────────────────────────────────────────
    # RetroArch's NCI exposes:
    #   * SAVE_STATE         — save to currently-selected slot (no reply)
    #   * LOAD_STATE         — load from currently-selected slot (no reply)
    #   * LOAD_STATE_SLOT N  — load from explicit slot (echoes command)
    #   * STATE_SLOT_PLUS / STATE_SLOT_MINUS — change current slot
    # There's NO "save_state_slot N" or "get_current_slot" — saving to a
    # specific slot requires walking the slot pointer to it first.

    async def save_state_current(self) -> None:
        await self.send("SAVE_STATE")

    async def load_state_current(self) -> None:
        await self.send("LOAD_STATE")

    async def load_state_slot(self, slot: int) -> None:
        await self.query(f"LOAD_STATE_SLOT {slot}")

    async def state_slot_plus(self) -> None:
        await self.send("STATE_SLOT_PLUS")

    async def state_slot_minus(self) -> None:
        await self.send("STATE_SLOT_MINUS")

    # ── Config / paths ──────────────────────────────────────────────────────

    async def get_config_param(self, name: str) -> str:
        """GET_CONFIG_PARAM — query select RetroArch config values by name."""
        r = (await self.query(f"GET_CONFIG_PARAM {name}")).decode().strip()
        # "GET_CONFIG_PARAM <name> <value>"
        prefix = f"GET_CONFIG_PARAM {name} "
        if not r.startswith(prefix):
            raise ValueError(f"unexpected GET_CONFIG_PARAM reply: {r}")
        return r[len(prefix):]

    # ── OPTION / CORE_OPTION ───────────────────────────────────────────────

    async def option_show(self, option: str | None = None) -> dict[str, str]:
        """`OPTION show [option]` — frontend options read where their state lives now,
        not from the settings behind them. With no name the whole list; with one, that
        option alone. `GET_OPTION <name>` is the same read under the older name.
        """
        command = "OPTION show" if option is None else f"OPTION show {option}"
        reply = (await self.query(command)).decode()
        rows = _parse_option_rows(reply, "OPTION")
        return {row[0]: row[1] for row in rows if len(row) >= 2}

    async def option_set(self, option: str, state: Literal["on", "off"] | float) -> str:
        """`OPTION set <option> on|off` — puts an option in a state and answers with the
        state it ended up in; asking for the state it is already in changes nothing.
        `volume` takes decibels instead of on/off, as a JSON-number-shaped float.
        """
        reply = (await self.query(f"OPTION set {option} {state}")).decode()
        rows = _parse_option_rows(reply, "OPTION")
        if not rows or len(rows[0]) < 2:
            raise ValueError(f"unexpected OPTION set reply: {reply.strip()}")
        return rows[0][1]

    async def core_option_show(self, key: str | None = None) -> dict[str, CoreOption]:
        """`CORE_OPTION show [key]` — the running core's own options. With no key the
        list (key, value, description per line); with a key, that option's line plus the
        values it takes. Needs content running — without it the command answers an error.
        """
        command = "CORE_OPTION show" if key is None else f"CORE_OPTION show {key}"
        reply = (await self.query(command)).decode()
        rows = _parse_option_rows(reply, "CORE_OPTION")
        options: dict[str, CoreOption] = {}
        for row in rows:
            option = CoreOption.from_row(row)
            if option is not None:
                options[option.key] = option
        return options

    async def core_option_set(self, key: str, value: str) -> CoreOption:
        """`CORE_OPTION set <key> <value>` — takes one of the values `CORE_OPTION show`
        lists and answers with the option's line; asking for the value it already has
        changes nothing. Whether a change applies at once is the core's to say.
        """
        reply = (await self.query(f"CORE_OPTION set {key} {value}")).decode()
        rows = _parse_option_rows(reply, "CORE_OPTION")
        option = CoreOption.from_row(rows[0]) if rows else None
        if option is None:
            raise ValueError(f"unexpected CORE_OPTION set reply: {reply.strip()}")
        return option

    # ── INPUT / PRESS / MENU ───────────────────────────────────────────────

    async def input_show(self, player: int | None = None) -> InputHeld:
        """`INPUT show [player]` — what the player's controller holds now, without
        changing anything; without a player, the first one's.
        """
        command = "INPUT show" if player is None else f"INPUT show {player}"
        return _parse_input_row((await self.query(command)).decode(), "INPUT")

    async def input_set(self, player: int, control: str, value: int) -> InputHeld:
        """`INPUT set <player> <control> <value>` — hold a button (1) or an axis
        (-32768..32767; 0 lets go) until it is set again or released; controls join
        with `+` (`right+a`). Answers with what the player holds afterwards.
        Achievements hardcore mode refuses it.
        """
        reply = (await self.query(f"INPUT set {player} {control} {value}")).decode()
        return _parse_input_row(reply, "INPUT")

    async def input_release(self, player: int | None = None) -> InputHeld:
        """`INPUT release [player]` — let go of what was held; without a player, every
        player's (the answer still describes the first).
        """
        command = "INPUT release" if player is None else f"INPUT release {player}"
        return _parse_input_row((await self.query(command)).decode(), "INPUT")

    async def press(self, player: int, control: str, frames: int, until: str | None = None) -> str:
        """`PRESS <player> <control> <frames> [until <condition>]` — hold the controls,
        run the frames, let go; `until` runs on until the condition holds (as
        RUN_UNTIL's, e.g. `1d == 0`), and what WATCH watches comes back as extra
        lines. Returns that raw reply: the command echoed, plus any watch lines.
        The frames run even when this query times out — a press longer than ~300
        frames outlasts the default 5s client timeout; build the client with a
        larger `timeout` for those.
        """
        command = f"PRESS {player} {control} {frames}"
        if until is not None:
            command += f" until {until}"
        reply = (await self.query(command)).decode()
        _raise_command_error(reply, "PRESS")
        return reply

    async def menu(
        self,
        action: MenuAction,
        *,
        text: str | None = None,
        index: int | None = None,
        from_: int | None = None,
    ) -> MenuView:
        """`MENU <action>` — RetroArch's own menu, not a game's: `open`/`close`,
        `show` (pages from `from_` — the MCP tool names it `from`, a keyword here),
        the cursor moves (`select`, `up`, `down`, `left`, `right`, `a`, `b`; `index`
        is taken by select/left/right/a), and `type` enters `text` whole into a
        keyboard prompt — the answer's `keyboard` says one is waiting. `MENU` is
        marked destructive: its entries include Quit, Close Content and Delete.
        """
        command = f"MENU {action}"
        if text is not None:
            command += f" {text}"
        elif index is not None:
            command += f" {index}"
        elif from_ is not None:
            command += f" from {from_}"
        return _parse_menu_reply((await self.query(command)).decode())


def _raise_command_error(reply: str, command: str) -> None:
    """Surface the line interface's `<command> ERROR <reason>` as an exception.

    Only a reply that is exactly that one line counts: a menu's success answer
    spans several lines, so a title that itself reads "ERROR ..." — a game
    named so — is not mistaken for a failure.
    """
    lines = reply.strip().splitlines()
    prefix = f"{command} ERROR "
    if len(lines) == 1 and lines[0].startswith(prefix):
        raise RuntimeError(f"{command} failed: {lines[0][len(prefix):].strip()}")


def _parse_option_rows(reply: str, command: str) -> list[list[str]]:
    """Split an `OPTION`/`CORE_OPTION` reply into its tab-separated rows.

    `<command> ERROR <reason>` is a failure the caller should surface as-is; lines
    without a tab (a bare "none" answer, the command's own echo) carry no row.
    """
    _raise_command_error(reply, command)
    rows: list[list[str]] = []
    for line in reply.splitlines():
        line = line.rstrip("\r")
        if "\t" in line:
            rows.append(line.split("\t"))
    return rows


def _parse_input_row(reply: str, command: str) -> InputHeld:
    """One `INPUT` reply: `<player>\\t<buttons>\\t<axes>`, with `none` standing for
    an empty field — buttons space separated, axes as `name=value` tokens.
    """
    _raise_command_error(reply, command)
    row = reply.strip().split("\t")
    if len(row) < 3:
        raise ValueError(f"unexpected {command} reply: {reply.strip()}")
    buttons = () if row[1] == "none" else tuple(row[1].split())
    axes = () if row[2] == "none" else tuple(row[2].split())
    return InputHeld(player=row[0], buttons=buttons, axes=axes)


def _parse_menu_reply(reply: str) -> MenuView:
    """Parse a `MENU` answer: `CLOSED` alone when the menu is shut, otherwise the
    title line, `PATH`, the `index\\tlabel\\tvalue` entry rows and `SELECTED` /
    `COUNT` — with `MESSAGE` or `KEYBOARD` lines where one waits on the user.
    """
    _raise_command_error(reply, "MENU")
    lines = [line.rstrip("\r") for line in reply.splitlines() if line.strip()]
    if not lines:
        raise ValueError("unexpected MENU reply: empty")
    if lines[0] == "CLOSED":
        return MenuView(closed=True)
    if not lines[0].startswith("MENU "):
        raise ValueError(f"unexpected MENU reply: {lines[0]}")
    view = MenuView(title=lines[0][len("MENU "):])
    entries: list[MenuEntry] = []
    for line in lines[1:]:
        if line.startswith("PATH "):
            view.path = line[len("PATH "):]
        elif line.startswith("SELECTED "):
            view.selected = int(line[len("SELECTED "):])
        elif line.startswith("COUNT "):
            view.count = int(line[len("COUNT "):])
        elif line.startswith("MESSAGE "):
            view.message = line[len("MESSAGE "):]
        elif line.startswith("KEYBOARD "):
            view.keyboard = line[len("KEYBOARD "):]
        elif "\t" in line:
            parts = line.split("\t", 2)
            entries.append(MenuEntry(index=parts[0], label=parts[1], value=parts[2] if len(parts) > 2 else ""))
    view.entries = tuple(entries)
    return view


def _parse_memory_reply(reply: str, expected_cmd: str, expected_len: int) -> bytes:
    """Parse a "READ_CORE_MEMORY <addr> b1 b2 b3 ..." (or READ_CORE_RAM) reply.

    Returns a bytes object. Raises on the documented "-1 <error>" failure shape.
    """
    tokens = reply.split()
    if not tokens or tokens[0] != expected_cmd:
        raise ValueError(f'unexpected reply prefix (got "{tokens[0] if tokens else ""}", expected "{expected_cmd}")')
    tail = tokens[2:]  # skip cmd and addr
    if not tail:
        raise ValueError(f"{expected_cmd} returned no bytes")
    # Failure shape: "<cmd> <addr> -1 <error_msg>"
    if tail[0] == "-1":
        err = " ".join(tail[1:]) or "(no error message)"
        raise RuntimeError(f"{expected_cmd} failed: {err}")
    out = bytearray()
    for i, token in enumerate(tail):
        try:
            v = int(token, 16)
        except ValueError:
            raise ValueError(f"{expected_cmd}: malformed byte at index {i}: {token!r}") from None
        if v < 0 or v > 255:
            raise ValueError(f"{expected_cmd}: malformed byte at index {i}: {token!r}")
        out.append(v)
    # Not strictly an error if short — RetroArch may clamp at memory-region boundaries.
    # Caller can decide what to do with a short read.
    return bytes(out)
