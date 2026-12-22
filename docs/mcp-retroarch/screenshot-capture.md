# mcp-retroarch — the screenshot capture mechanism

This project is an MCP server of its own: a Python process (official
`mcp` SDK, lowlevel API) on the stdio transport that bridges to a running
RetroArch over UDP — NCI on :55355 and Network Gamepad on :55400. The
full tool list and configuration live in the top-level `README.md`; this
document covers only the screenshot capture mechanism and why it looks
the way it does.

## The flow

`retroarch_screenshot` captures through whichever channel can deliver the
picture, preferring the built-in MCP server (nightly builds):

- **Built-in channel (preferred):** the server calls the built-in MCP
  server's `SCREENSHOT`, which answers synchronously with the inline PNG
  and the written file's path. The capture ID is registered in the cache
  tied to that path, and the tool's reply embeds the image plus the path.
- **NCI fallback:** RetroArch's `SCREENSHOT` NCI command is fire-and-forget
  with no identifier, and its filename timestamp has only second resolution,
  so the server supplies the missing correlation itself: it records the
  capture moment (`time.time()`) under an opaque 8-hex-char ID in an
  in-process LRU cache (`OrderedDict`; default cap 50 entries, relaxable
  via the `RETROARCH_SCREENSHOT_ID_CACHE_LIMIT` environment setting),
  sends the NCI command, and returns the ID.

`retroarch_screenshot_result(id)` resolves the ID: a built-in-channel
capture reads the cached file path directly — no directory scan, because
the file is already established; an NCI capture's timestamp is matched
against the candidate screenshot directories (install-root sibling
convention) for PNG files whose mtime falls within ±3 seconds, returning
the single match — or the three closest — as inline `ImageContent`
blocks. Zero-byte files (write still in flight) are skipped and the scan
polls for up to ~5 seconds. An unknown ID answers with an error listing
the five most recent capture IDs and their millisecond-precision
timestamps.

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
builds (e.g. 1.22.2, which has no built-in server) the file-based flow
is the only option; on nightly builds `retroarch_screenshot` prefers the
built-in channel's synchronous inline reply, and the ID/mtime machinery
then serves only as the NCI fallback.