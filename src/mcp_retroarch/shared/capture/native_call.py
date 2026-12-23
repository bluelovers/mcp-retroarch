from __future__ import annotations

from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from mcp_retroarch.client.native_mcp import NativeMCPClient


async def try_native_call(
    native: NativeMCPClient,
    tool: str,
    arguments: dict[str, Any] | None = None,
) -> dict[str, Any] | None:
    """Invoke a built-in-MCP tool and return its result, or None when the channel cannot deliver it.

    An unreachable channel, a rejected bearer token, HTTP/JSON-RPC
    failures, an unexpected reply shape, and a tool-level isError result
    all collapse to None so the caller can degrade to its fallback
    channel instead of surfacing a channel outage as an error.
    """
    try:
        result = await native.call_tool(tool, arguments)
    except (OSError, TimeoutError, RuntimeError, ValueError):
        return None
    if isinstance(result, dict) and not result.get("isError"):
        return result
    return None
