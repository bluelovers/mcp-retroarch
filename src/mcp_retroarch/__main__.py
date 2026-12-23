import asyncio
import os
import sys
from mcp.server.lowlevel import Server
from mcp.server.stdio import stdio_server
from mcp_retroarch import __version__
from mcp_retroarch.client.native_mcp import NativeMCPClient
from mcp_retroarch.client.retroarch import RetroArchClient
from mcp_retroarch.client.retropad import RetropadClient
from mcp_retroarch.shared.config.settings import (
    DEFAULT_NATIVE_MCP_PORT,
    DEFAULT_NCI_PORT,
    DEFAULT_RETROPAD_BASE_PORT,
    DEFAULT_RETROARCH_HOST,
    env_int,
    env_str,
)
from mcp_retroarch.tools import SERVER_INSTRUCTIONS, register_tools


async def _run() -> None:
    host = env_str("RETROARCH_HOST", DEFAULT_RETROARCH_HOST)
    port = env_int("RETROARCH_PORT", DEFAULT_NCI_PORT)
    retropad_host = env_str("RETROARCH_RETROPAD_HOST", host)
    retropad_base_port = env_int("RETROARCH_RETROPAD_BASE_PORT", DEFAULT_RETROPAD_BASE_PORT)
    native_mcp_host = env_str("RETROARCH_NATIVE_MCP_HOST", host)
    native_mcp_port = env_int("RETROARCH_NATIVE_MCP_PORT", DEFAULT_NATIVE_MCP_PORT)
    # The deployment supplies the bearer token via RETROARCH_MCP_TOKEN (RetroArch
    # generates it on first start); without one the built-in server answers HTTP
    # 401, which retroarch_probe reports as open_unauthorized rather than
    # treating the channel as dead.
    native_mcp_token = os.environ.get("RETROARCH_MCP_TOKEN")

    ra = RetroArchClient(host=host, port=port)
    pad = RetropadClient(host=retropad_host, base_port=retropad_base_port)
    native = NativeMCPClient(host=native_mcp_host, port=native_mcp_port, token=native_mcp_token)

    server = Server("mcp-retroarch", instructions=SERVER_INSTRUCTIONS)
    register_tools(server, ra, pad, native)

    async def _probe() -> None:
        try:
            await ra.connect()
            v = await ra.get_version()
            sys.stderr.write(f"[mcp-retroarch] connected to {ra.describe_target()} — RetroArch {v}\n")
        except Exception as err:
            sys.stderr.write(
                f"[mcp-retroarch] note: RetroArch not reachable yet ({ra.describe_target()}): {err}\n"
                f"             Enable Network Commands in retroarch.cfg (network_cmd_enable / network_cmd_port)\n"
                f"             or Settings > Network > Network Commands. Tool calls will connect on demand.\n"
            )

    # Bring up the MCP transport immediately — don't block startup on reaching
    # RetroArch. Introspection (tools/list) must respond fast even with no
    # emulator running. The connectivity probe runs in the background and just
    # logs its result; individual tool calls each (re)connect on demand.
    async with stdio_server() as (read_stream, write_stream):
        sys.stderr.write(f"[mcp-retroarch] MCP server ready (stdio) v{__version__}\n")
        asyncio.create_task(_probe())  # fire-and-forget, mirrors TS behavior
        await server.run(read_stream, write_stream, server.create_initialization_options())


def main() -> None:
    try:
        asyncio.run(_run())
    except Exception as err:
        sys.stderr.write(f"[mcp-retroarch] fatal: {err}\n")
        sys.exit(1)


if __name__ == "__main__":
    main()
