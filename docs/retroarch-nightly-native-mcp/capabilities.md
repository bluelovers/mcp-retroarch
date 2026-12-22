# RetroArch nightly's built-in MCP server — capabilities

RetroArch master (shipped as the nightly Windows builds) contains a
built-in MCP server (`network/mcp_server.c`, documented in the RetroArch
repo as `docs/mcp-server.md`). It is a second command interface beside
UDP NCI and stdin: every network command is exposed as an MCP tool, and
tool calls run through the same command handlers. It is off by default.

## Enabling it

In **Settings > Network**, turn on **MCP Server**. The related keys:

| Key | Default | Meaning |
| --- | --- | --- |
| `mcp_server_enable` | `false` | Runs the server; takes effect on the next start |
| `mcp_server_port` | `55357` | TCP port |
| `mcp_server_token` | (generated) | Bearer token every request must send; made on first start, kept in the keychain, never in `retroarch.cfg` |
| `mcp_server_bind_address` | `127.0.0.1` | Listen address; `retroarch.cfg` only |

The start log reports the address: `[MCP] Listening on http://127.0.0.1:55357/mcp.`

## Transports

- **Streamable HTTP**: `POST http://127.0.0.1:55357/mcp` with
  `Authorization: Bearer <token>`. The 2026-07-28 protocol revision is
  stateless: each request names its version in `params._meta` and the
  `MCP-Protocol-Version` header must match; older revisions (2025-11-25
  and earlier) open with `initialize`.
- **stdio**: launch with `--mcp-stdio`; newline-delimited JSON-RPC on
  stdin/stdout, no token needed (only the starting process holds the
  pipes). Closing stdin quits RetroArch. The MCP Server setting is not
  required for this transport.

## Tool surface

Verified against the installed nightly build: 32 tools, one per network
command — `GET_STATUS`, `GET_FRAME`, `SCREENSHOT`, `STATE`, `RUN_FRAMES`,
`PRESS`, `RUN_UNTIL`, `STEPS`, `WATCH`, `READ_CORE_MEMORY`,
`WRITE_CORE_MEMORY`, `GET_MEMORY_MAP`, `LIST_CORES`, `LIST_PLAYLISTS`,
`GET_PLAYLIST`, `LOAD_CONTENT`, `CLOSE_CONTENT`, `RESET`, `MENU`, `QUIT`,
and so on. Parameters are named and typed in each tool's `inputSchema`.
The screenshot tools (`SCREENSHOT`, `GET_FRAME`) and the mechanism by
which their pictures reach the client are in `screenshot-tools.md`.

## Version availability

- Stable **v1.22.2** does not have the server: its tree contains no
  `network/mcp_server.c`, and its `command.c` has no `GET_FRAME` /
  `reply_image_to`.
- Master and the nightly builds do. Note that master's `version.all`
  still declares `PACKAGE_VERSION "1.22.2"`, so the NCI `VERSION` command
  reports `1.22.2` even on a nightly build — the version string alone
  can't tell the two apart. An open TCP port 55357 is the reliable signal.