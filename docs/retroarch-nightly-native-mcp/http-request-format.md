# RetroArch nightly's built-in MCP server — HTTP request format

How a client formats a request to the built-in server's Streamable HTTP
transport. The server's capabilities are in `capabilities.md`; its
screenshot tools are in `screenshot-tools.md`.

## How the requests were made

Plain JSON-RPC over the Streamable HTTP transport: `POST` to
`http://127.0.0.1:55357/mcp` with `Content-Type: application/json`,
`Accept: application/json, text/event-stream`,
`Authorization: Bearer <token>` and `MCP-Protocol-Version: 2026-07-28`.
The token was supplied by the user (kept in the keychain by RetroArch,
never written into this repository).

Observed: a request without the bearer token — or with a bogus one —
answers HTTP 401 with an empty body; with the real token, HTTP 200.