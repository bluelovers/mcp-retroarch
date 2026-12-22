# Dump RetroArch's built-in MCP server tool definitions into tests/cache/.
#
# Talks to the server over the Streamable HTTP transport via NativeMCPClient
# (src/mcp_retroarch/client/native_mcp.py) and caches the raw tools/list
# payload — one JSON object per network command, each with its typed
# inputSchema — for offline inspection. Run through the project's runner so
# the environment supplies RETROARCH_MCP_TOKEN:
#
#   ./run-by-auto.bat tests/scripts/dump_native_mcp_tools.py

import asyncio
import json
import os
from pathlib import Path

from mcp_retroarch.client.native_mcp import NativeMCPClient

CACHE_PATH = Path(__file__).resolve().parents[1] / "cache" / "native_mcp_tools.json"


async def dump_native_mcp_tools() -> None:
    host = os.environ.get("RETROARCH_NATIVE_MCP_HOST", "127.0.0.1")
    port = int(os.environ.get("RETROARCH_NATIVE_MCP_PORT", "55357"))
    token = os.environ.get("RETROARCH_MCP_TOKEN")

    client = NativeMCPClient(host=host, port=port, token=token)
    tools = await client.list_tools()

    CACHE_PATH.parent.mkdir(parents=True, exist_ok=True)
    CACHE_PATH.write_text(json.dumps(tools, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"wrote {len(tools)} tool definitions to {CACHE_PATH}")


if __name__ == "__main__":
    asyncio.run(dump_native_mcp_tools())