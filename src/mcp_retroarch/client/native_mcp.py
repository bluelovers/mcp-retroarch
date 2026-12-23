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
#     JSON-RPC framing. OPTION and CORE_OPTION are the one exception: as
#     row-answering tools with typed parameters they get named methods
#     mirroring the UDP client's, which read structuredContent.rows.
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
from mcp_retroarch.shared.protocol.options import parse_option_values

# The protocol revision the built-in server's stateless transport expects:
# every request names it in params._meta, and the MCP-Protocol-Version
# header must match. Older revisions (2025-11-25 and earlier) use an
# initialize handshake this client does not implement.
NATIVE_MCP_PROTOCOL_VERSION = "2026-07-28"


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


class NativeMCPClient:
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
        client-side — OPTION and CORE_OPTION are the named-method exception
        noted in the header.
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

    # ── OPTION / CORE_OPTION ───────────────────────────────────────────────

    async def _option_rows(self, tool: str, arguments: dict[str, Any]) -> list[dict[str, Any]]:
        """Call an option tool and return its structuredContent rows.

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
        rows = structured.get("rows") if isinstance(structured, dict) else None
        if not isinstance(rows, list):
            raise ValueError(f"unexpected {tool} result without rows: {result!r}")
        return rows

    async def option_show(self, option: str | None = None) -> dict[str, str]:
        """The `OPTION` tool's `show` — frontend options as name -> state; with a
        name, that option alone, as `OPTION show` answers it over UDP.
        """
        arguments: dict[str, Any] = {"action": "show"}
        if option is not None:
            arguments["option"] = option
        rows = await self._option_rows("OPTION", arguments)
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
        rows = await self._option_rows("OPTION", arguments)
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
        rows = await self._option_rows("CORE_OPTION", arguments)
        return {option.key: option for option in map(_core_option_from_row, rows)}

    async def core_option_set(self, key: str, value: str) -> CoreOption:
        """The `CORE_OPTION` tool's `set` — the option's line after asking for one of
        the values `show` lists for the key.
        """
        rows = await self._option_rows("CORE_OPTION", {"action": "set", "option": key, "value": value})
        if not rows:
            raise ValueError(f"unexpected CORE_OPTION set result: {rows!r}")
        return _core_option_from_row(rows[0])