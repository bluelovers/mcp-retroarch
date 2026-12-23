# Snapshot RetroArch's mcp-server.md into tests/cache/docs/.
#
# The upstream doc is the reference for the built-in MCP server's surface —
# the OPTION / CORE_OPTION / STATE families, structuredContent rows, tool
# hints — so a local copy lets that contract be read without hitting GitHub
# each time. It tracks the master branch, which can be ahead of the RetroArch
# build actually running; re-run only when the copy looks stale.

import urllib.request
from pathlib import Path

DOC_URL = "https://raw.githubusercontent.com/libretro/RetroArch/master/docs/mcp-server.md"
CACHE_PATH = Path(__file__).resolve().parents[1] / "cache" / "docs" / "mcp-server.md"


def fetch_mcp_server_doc() -> None:
    with urllib.request.urlopen(DOC_URL, timeout=30) as response:
        raw = response.read()
    # Bytes, not decoded text: the snapshot stays byte-identical to upstream,
    # with no line-ending translation on the way to disk.
    CACHE_PATH.parent.mkdir(parents=True, exist_ok=True)
    CACHE_PATH.write_bytes(raw)
    print(f"wrote {len(raw)} bytes from {DOC_URL} to {CACHE_PATH}")


if __name__ == "__main__":
    fetch_mcp_server_doc()
