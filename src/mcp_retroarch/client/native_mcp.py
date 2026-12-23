# Bridge client for RetroArch's built-in ("native") MCP server
# ─────────────────────────────────────────────────────────────
# The nightly Windows builds ship a built-in MCP server
# (network/mcp_server.c) that exposes every network command as an MCP
# tool — a second command interface beside UDP NCI and stdin. This module
# is that server's bridge client: the HTTP side an MCP caller uses to
# drive a running RetroArch. Documented in
# docs/retroarch-nightly-native-mcp/capabilities.md.
#
# Wire format (Streamable HTTP transport):
#   POST http://127.0.0.1:55357/mcp        (mcp_server_port)
#     Content-Type: application/json
#     Accept: application/json, text/event-stream
#     Authorization: Bearer <token>         (set via RETROARCH_MCP_TOKEN;
#                                            RetroArch generates it on first
#                                            start)
#     MCP-Protocol-Version: 2026-07-28     (must match params._meta)
#
#   Bodies are JSON-RPC 2.0. The 2026-07-28 revision is stateless: every
#   request names its protocol version in params._meta (under the
#   MCP-standard `protocolVersion` key), so there is no initialize
#   handshake and no session to track — each POST stands on its own.
#   Older revisions (2025-11-25 and earlier) open with `initialize`;
#   this client targets the current stateless revision only.
#
#   A request without the bearer token — or with a bogus one — answers
#   HTTP 401 with an empty body; with the real token, HTTP 200. A 200
#   body may arrive as application/json or as text/event-stream frames;
#   both carry the same JSON-RPC object (_unwrap_jsonrpc handles both).
#
# The server is off by default: Settings > Network > MCP Server
# (mcp_server_enable / mcp_server_port / mcp_server_token). Supply the
# bearer token to the client via RETROARCH_MCP_TOKEN.
#
# Two contrasts with the sibling UDP clients are deliberate:
#   * No serialization (unlike retroarch.py) — each HTTP POST is a
#     self-contained request/response, so concurrent calls need no lock.
#   * No hand-parsed protocol (unlike both UDP clients) — the server's
#     tools/list is the source of truth for its tool surface and each
#     tool's typed inputSchema, so this client only bridges transport and
#     JSON-RPC framing. The option, input and menu families are the one
#     exception: OPTION, CORE_OPTION, INPUT and PRESS get named methods
#     mirroring the UDP client's, which read structuredContent; MENU and
#     the button/controller layer ride the shared mixins both clients
#     inherit.
#
# A stdio transport also exists (launch RetroArch with --mcp-stdio;
# newline-delimited JSON-RPC on stdin/stdout, no token needed), but those
# pipes belong to the process that starts RetroArch — an external bridge
# client uses the HTTP transport.

import asyncio
import json
import urllib.error
import urllib.request
from typing import Any, Literal

from mcp_retroarch.client.retroarch import CoreOption
from mcp_retroarch.shared.config.settings import (
    DEFAULT_CLIENT_TIMEOUT_SECONDS,
    DEFAULT_NATIVE_MCP_PORT,
    DEFAULT_RETROARCH_HOST,
)
from mcp_retroarch.shared.protocol.input import (
    InputControlMixin,
    InputHeld,
)
from mcp_retroarch.shared.protocol.menu import (
    MenuAction,
    MenuEntry,
    MenuNavigationMixin,
    MenuView,
)
from mcp_retroarch.shared.protocol.options import parse_option_values

# The protocol revision the built-in server's stateless transport expects:
# every request names it in params._meta, and the MCP-Protocol-Version
# header must match. Older revisions (2025-11-25 and earlier) use an
# initialize handshake this client does not implement.
NATIVE_MCP_PROTOCOL_VERSION = "2026-07-28"

# One RUN_FRAMES request runs at most nine seconds of frames (540 at 60fps);
# longer runs are split into consecutive requests — the server invites the
# repeat with "ask again to run more".
_RUN_FRAMES_CHUNK = 540


class NativeMCPHTTPError(RuntimeError):
    """A non-2xx HTTP answer from the built-in MCP server.

    Subclasses RuntimeError so plain `except RuntimeError` callers keep
    working; the `code` attribute exists so a connectivity probe can
    separate the documented 401 shape (missing/bogus bearer token — the
    port IS open) from other server-side failures.
    """

    def __init__(self, code: int, message: str) -> None:
        super().__init__(message)
        self.code = code


def _unwrap_jsonrpc(raw: bytes, content_type: str) -> Any:
    """Extract the JSON-RPC response object from an HTTP 200 body.

    The Streamable HTTP transport may answer with application/json or with
    text/event-stream frames; for a stateless single request both carry the
    one JSON-RPC response object.
    """
    if "text/event-stream" not in content_type:
        return json.loads(raw)
    # SSE: keep the last data frame that parses as JSON — a stateless
    # request's single response is the final frame.
    response: Any = None
    for line in raw.decode("utf-8", "replace").splitlines():
        if not line.startswith("data:"):
            continue
        try:
            response = json.loads(line[len("data:"):].strip())
        except json.JSONDecodeError:
            continue
    if response is None:
        raise ValueError("the built-in MCP server's event stream carried no JSON-RPC payload")
    return response


def _core_option_from_row(row: dict[str, Any]) -> CoreOption:
    """Build a CoreOption from one structuredContent row.

    `values` is the `|`-separated string the schema gives only where the
    option was asked for by key — absent elsewhere, as in the UDP replies.
    """
    values = row.get("values")
    return CoreOption(
        key=str(row["key"]),
        value=str(row["value"]),
        description=str(row.get("description", "")),
        values=parse_option_values(str(values)) if values else (),
    )


def _input_held_from_rows(rows: list[dict[str, Any]]) -> InputHeld:
    """The INPUT tool's one row (player, buttons, axes) as the shared InputHeld.

    `buttons` and `axes` arrive as space-separated strings — `none` where
    nothing is held, the axes as `name=value` tokens — as on the wire.
    """
    if not rows:
        raise ValueError("unexpected INPUT result with no rows")
    row = rows[0]
    buttons = str(row.get("buttons", ""))
    axes = str(row.get("axes", ""))
    return InputHeld(
        player=str(row["player"]),
        buttons=() if buttons == "none" else tuple(buttons.split()),
        axes=() if axes == "none" else tuple(axes.split()),
    )


def _menu_view_from_content(content: dict[str, Any]) -> MenuView:
    """The MENU tool's structuredContent as the shared MenuView."""
    rows = content.get("rows")
    return MenuView(
        closed=bool(content.get("closed", False)),
        title=str(content.get("title", "")),
        path=content.get("path"),
        entries=tuple(
            MenuEntry(
                index=str(row.get("index", "")),
                label=str(row.get("label", "")),
                value=str(row.get("value", "")),
            )
            for row in (rows if isinstance(rows, list) else [])
        ),
        selected=content.get("selected"),
        count=content.get("count"),
        keyboard=content.get("keyboard"),
        message=content.get("message"),
        more=bool(content.get("more", False)),
        next=content.get("next"),
    )


class NativeMCPClient(MenuNavigationMixin, InputControlMixin):
    """Async bridge client for RetroArch's built-in MCP server (Streamable HTTP)."""

    def __init__(
        self,
        host: str = DEFAULT_RETROARCH_HOST,
        port: int = DEFAULT_NATIVE_MCP_PORT,
        token: str | None = None,
        timeout: float = DEFAULT_CLIENT_TIMEOUT_SECONDS,
    ) -> None:
        self.host = host
        self.port = port
        self.token = token
        self.timeout = timeout
        self._rpc_id = 0

    def describe_target(self) -> str:
        return f"http {self.host}:{self.port}/mcp"

    # ── JSON-RPC transport ────────────────────────────────────────────────

    def _headers(self) -> dict[str, str]:
        headers = {
            "Content-Type": "application/json",
            "Accept": "application/json, text/event-stream",
            # Must match the protocol version named in params._meta.
            "MCP-Protocol-Version": NATIVE_MCP_PROTOCOL_VERSION,
        }
        if self.token:
            headers["Authorization"] = f"Bearer {self.token}"
        return headers

    def _encode_request(self, method: str, params: dict[str, Any]) -> bytes:
        self._rpc_id += 1
        return json.dumps(
            {
                "jsonrpc": "2.0",
                "id": self._rpc_id,
                "method": method,
                "params": {
                    # The stateless revision names its protocol version in
                    # params._meta on every request — no handshake needed.
                    "_meta": {"protocolVersion": NATIVE_MCP_PROTOCOL_VERSION},
                    **params,
                },
            }
        ).encode()

    def _send_sync(self, body: bytes) -> tuple[bytes, str]:
        req = urllib.request.Request(
            f"http://{self.host}:{self.port}/mcp",
            data=body,
            headers=self._headers(),
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=self.timeout) as resp:
            return resp.read(), resp.headers.get("Content-Type", "")

    async def _request(self, method: str, params: dict[str, Any]) -> Any:
        body = self._encode_request(method, params)
        try:
            raw, content_type = await asyncio.to_thread(self._send_sync, body)
        except TimeoutError as err:
            raise TimeoutError(
                f'RetroArch built-in MCP request "{method}" timed out after {self.timeout}s '
                "— is RetroArch (nightly) running with the MCP server enabled? "
                "(Settings > Network > MCP Server)"
            ) from err
        except urllib.error.HTTPError as err:
            # HTTPError subclasses URLError — it must be caught first.
            # The empty-body 401 is the documented missing/bogus-token shape.
            if err.code == 401:
                raise NativeMCPHTTPError(
                    401,
                    "the built-in MCP server answered HTTP 401: the bearer token is missing "
                    "or invalid — set RETROARCH_MCP_TOKEN to the token RetroArch generated "
                    "on first start",
                ) from None
            raise NativeMCPHTTPError(err.code, f"the built-in MCP server answered HTTP {err.code}: {err.reason}") from None
        except urllib.error.URLError as err:
            raise OSError(
                f"cannot reach the built-in MCP server at {self.describe_target()} — "
                "install a RetroArch nightly build with MCP support, set "
                "mcp_server_enable = true, and restart RetroArch so it generates the "
                "bearer token; then set RETROARCH_MCP_TOKEN"
            ) from err
        response = _unwrap_jsonrpc(raw, content_type)
        if isinstance(response, dict) and "error" in response:
            err = response["error"]
            raise RuntimeError(
                f"the built-in MCP server reported a JSON-RPC error {err.get('code')}: {err.get('message')}"
            )
        return response.get("result") if isinstance(response, dict) else response

    # ── MCP surface ────────────────────────────────────────────────────────

    async def list_tools(self) -> list[dict[str, Any]]:
        """Return the server's tool definitions — one per network command.

        The surface spans GET_STATUS, GET_FRAME, SCREENSHOT, STATE,
        RUN_FRAMES, PRESS, RUN_UNTIL, STEPS, WATCH, and others; each tool's
        parameters are named and typed in its inputSchema. The server is the
        source of truth for its own surface, so nothing else is redeclared
        client-side — the option/input/menu families are the named-method
        exception noted in the header.
        """
        result = await self._request("tools/list", {})
        if isinstance(result, dict):
            tools = result.get("tools")
            if isinstance(tools, list):
                return tools
        raise ValueError(f"unexpected tools/list result: {result!r}")

    async def call_tool(self, name: str, arguments: dict[str, Any] | None = None) -> dict[str, Any]:
        """Invoke one of the server's tools and return its raw MCP result.

        The result is the tools/call result object: a `content` array of
        text/image blocks — SCREENSHOT and GET_FRAME answer with inline PNG
        image content — plus an `isError` flag. Tool-level failures arrive
        as `isError: true` with the server's message in the content; that
        is data for the caller to inspect, not an exception. Transport,
        HTTP and JSON-RPC failures do raise.
        """
        params: dict[str, Any] = {"name": name}
        if arguments:
            params["arguments"] = arguments
        result = await self._request("tools/call", params)
        if isinstance(result, dict):
            return result
        raise ValueError(f"unexpected tools/call result for {name!r}: {result!r}")

    # ── Typed tool methods ─────────────────────────────────────────────────

    async def _tool_content(self, tool: str, arguments: dict[str, Any]) -> dict[str, Any]:
        """Call a tool and return its structuredContent.

        Tool-level failures (no such option, no core running) arrive as
        `isError: true` with the server's message in the content — the same
        fact the UDP clients see as `<NAME> ERROR <reason>`, so they raise
        here rather than pass through as data.
        """
        result = await self.call_tool(tool, arguments)
        if result.get("isError"):
            message = "".join(
                block.get("text", "") for block in result.get("content", []) if isinstance(block, dict)
            )
            raise RuntimeError(f"{tool} failed: {message.strip()}")
        structured = result.get("structuredContent")
        if not isinstance(structured, dict):
            raise ValueError(f"unexpected {tool} result without structuredContent: {result!r}")
        return structured

    async def _tool_rows(self, tool: str, arguments: dict[str, Any]) -> list[dict[str, Any]]:
        """Call a row-answering tool and return its structuredContent rows."""
        structured = await self._tool_content(tool, arguments)
        rows = structured.get("rows")
        if not isinstance(rows, list):
            raise ValueError(f"unexpected {tool} result without rows: {structured!r}")
        return rows

    async def option_show(self, option: str | None = None) -> dict[str, str]:
        """The `OPTION` tool's `show` — frontend options as name -> state; with a
        name, that option alone, as `OPTION show` answers it over UDP.
        """
        arguments: dict[str, Any] = {"action": "show"}
        if option is not None:
            arguments["option"] = option
        rows = await self._tool_rows("OPTION", arguments)
        return {str(row["option"]): str(row["value"]) for row in rows}

    async def option_set(self, option: str, state: Literal["on", "off"] | float) -> str:
        """The `OPTION` tool's `set` — the state the option ended up in; `volume`
        takes decibels as `value` in place of a state.
        """
        arguments: dict[str, Any] = {"action": "set", "option": option}
        if isinstance(state, str):
            arguments["state"] = state
        else:
            arguments["value"] = state
        rows = await self._tool_rows("OPTION", arguments)
        if not rows or "value" not in rows[0]:
            raise ValueError(f"unexpected OPTION set result: {rows!r}")
        return str(rows[0]["value"])

    async def core_option_show(self, key: str | None = None) -> dict[str, CoreOption]:
        """The `CORE_OPTION` tool's `show` — the running core's options; with a key,
        that option plus the values it takes. Needs content running, as on UDP.
        """
        arguments: dict[str, Any] = {"action": "show"}
        if key is not None:
            arguments["option"] = key
        rows = await self._tool_rows("CORE_OPTION", arguments)
        return {option.key: option for option in map(_core_option_from_row, rows)}

    async def core_option_set(self, key: str, value: str) -> CoreOption:
        """The `CORE_OPTION` tool's `set` — the option's line after asking for one of
        the values `show` lists for the key.
        """
        rows = await self._tool_rows("CORE_OPTION", {"action": "set", "option": key, "value": value})
        if not rows:
            raise ValueError(f"unexpected CORE_OPTION set result: {rows!r}")
        return _core_option_from_row(rows[0])

    # ── INPUT / PRESS / MENU ───────────────────────────────────────────────

    async def input_show(self, player: int | None = None) -> InputHeld:
        """The `INPUT` tool's `show` — what the player holds now, without changing
        it; without a player, the first one's.
        """
        arguments: dict[str, Any] = {"action": "show"}
        if player is not None:
            arguments["player"] = player
        return _input_held_from_rows(await self._tool_rows("INPUT", arguments))

    async def input_set(self, player: int, control: str, value: int) -> InputHeld:
        """The `INPUT` tool's `set` — hold a button (1) or an axis (-32768..32767;
        0 lets go) until released; controls join with `+` (`right+a`). Achievements
        hardcore mode refuses it.
        """
        arguments = {"action": "set", "player": player, "control": control, "value": value}
        return _input_held_from_rows(await self._tool_rows("INPUT", arguments))

    async def input_release(self, player: int | None = None) -> InputHeld:
        """The `INPUT` tool's `release` — let go; without a player, everyone's
        (the answer still describes the first).
        """
        arguments: dict[str, Any] = {"action": "release"}
        if player is not None:
            arguments["player"] = player
        return _input_held_from_rows(await self._tool_rows("INPUT", arguments))

    async def press(self, player: int, control: str, frames: int, until: str | None = None) -> dict[str, Any]:
        """The `PRESS` tool — hold, run the frames, let go; `until` runs on until the
        condition holds. Returns structuredContent: the frames run, what WATCH
        watches, and with `until` what it waited on (met/waiting/value).
        """
        arguments: dict[str, Any] = {"player": player, "control": control, "frames": frames}
        if until is not None:
            arguments["until"] = until
        return await self._tool_content("PRESS", arguments)

    async def run_frames(self, count: int) -> tuple[int, str | None]:
        """The built-in server's `RUN_FRAMES` for `count` frames, split into
        _RUN_FRAMES_CHUNK-sized requests — one request runs at most nine seconds
        of frames, and the server invites the repeat ("ask again to run more").

        Answers the frames actually run and the failure reason; the reason is
        None once every frame has run.
        """
        ran = 0
        while ran < count:
            chunk = min(count - ran, _RUN_FRAMES_CHUNK)
            try:
                result = await self.call_tool("RUN_FRAMES", {"count": chunk})
            except (OSError, TimeoutError, RuntimeError, ValueError) as err:
                return ran, str(err)
            if result.get("isError"):
                message = "".join(
                    block.get("text", "") for block in result.get("content", []) if isinstance(block, dict)
                )
                return ran, message.strip() or "RUN_FRAMES reported an error"
            ran += chunk
        return ran, None

    async def menu(
        self,
        action: MenuAction,
        *,
        text: str | None = None,
        index: int | None = None,
        from_: int | None = None,
    ) -> MenuView:
        """The `MENU` tool — RetroArch's own menu, not a game's, answering as the
        UDP client's `menu()`; `from_` is the tool's `from` (`from` is a keyword
        here too).
        """
        arguments: dict[str, Any] = {"action": action}
        if text is not None:
            arguments["text"] = text
        elif index is not None:
            arguments["index"] = index
        elif from_ is not None:
            arguments["from"] = from_
        return _menu_view_from_content(await self._tool_content("MENU", arguments))