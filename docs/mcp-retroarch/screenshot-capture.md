# mcp-retroarch — the screenshot capture mechanism

This project is an MCP server of its own: a Python process (official
`mcp` SDK, lowlevel API) on the stdio transport that bridges to a running
RetroArch over UDP — NCI on :55355 and Network Gamepad on :55400. The
full tool list and configuration live in the top-level `README.md`; this
document covers only the screenshot capture mechanism and why it looks
the way it does.

## The flow (file-based, because the NCI is text-only)

RetroArch's `SCREENSHOT` NCI command is fire-and-forget with no
identifier, and its filename timestamp has only second resolution, so
this server supplies the missing correlation itself:

1. `retroarch_screenshot` records the capture moment (`time.time()`)
   under an opaque 8-hex-char ID in an in-process LRU cache
   (`OrderedDict`; default cap 50 entries, relaxable via the
   `RETROARCH_SCREENSHOT_ID_CACHE_LIMIT` environment setting), sends the
   NCI command, and returns the ID.
2. `retroarch_screenshot_result(id)` looks the timestamp up in the cache,
   scans the candidate screenshot directories (install-root sibling
   convention) for PNG files whose mtime falls within ±3 seconds of the
   capture moment, and returns the single match — or the three closest —
   as inline `ImageContent` blocks. Zero-byte files (write still in
   flight) are skipped and the scan polls for up to ~5 seconds.
3. An unknown ID answers with an error listing the five most recent
   capture IDs and their millisecond-precision timestamps.

The image therefore reaches the calling model without the model ever
touching a filesystem path; the file round-trip happens entirely inside
RetroArch and this server.

## Why not just use RetroArch's built-in MCP server

Only RetroArch's built-in MCP server (nightly/master builds) can return
the picture inline over the wire — its `SCREENSHOT` and `GET_FRAME` tools
embed the PNG in the response, documented in
`../retroarch-nightly-native-mcp/screenshot-tools.md`. The UDP NCI path used by
this server carries no image channel, so the filesystem is the only
confirmation RetroArch gives that a shot landed. On stable RetroArch
builds (e.g. 1.22.2, which has no built-in server) this flow is the
only option; on nightly builds the built-in server offers a direct
inline-image alternative that makes the ID/mtime machinery redundant.