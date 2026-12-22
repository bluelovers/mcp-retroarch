# RetroArch nightly's built-in MCP server — screenshot tools

The built-in MCP server's two screenshot tools, the mechanism by which
the picture reaches the client, and the behavior observed on 2026-12-22
against the installed nightly build. The rest of the server's surface
(enabling, transports, tool list, version availability) is in
`capabilities.md`.

## The tools

- **`SCREENSHOT`** (no arguments): takes the shot at once and answers
  with the picture itself as inline image content (PNG, up to 4 MiB)
  plus the file path as text. The PNG is still written to RetroArch's
  screenshot directory, but the client never has to reach for it.
- **`GET_FRAME`** (`size`: 64–640, default 320): the look without the
  file — the running content's current frame, scaled to fit a `size`-pixel
  square (never scaled up), returned as inline image content with text
  `GET_FRAME <w>x<h>`. Nothing is written: no file, no history entry, no
  notification. Requires running content; refused while another screenshot
  is in flight.

## How the picture reaches the client (mechanism)

The command layer delivers the finished frame through `reply_image_to`
(`command_screenshot_done()` in `command.c`) — a callback only interfaces
that assign it receive. The NCI UDP interface never assigns it (calloc
leaves it NULL), so over UDP `GET_FRAME` answers `this interface carries
no image; SCREENSHOT writes one to a file`. Inline images therefore
exist only through the MCP server's HTTP/stdio transports.

This is also why this project's UDP-bridged server falls back to a
file-based screenshot flow: `../mcp-retroarch/screenshot-capture.md`.

## Observed behavior (2026-12-22)

Requests were plain JSON-RPC POSTs in the format documented in
`http-request-format.md`.

- `GET_FRAME` (`size: 320`) → inline PNG 256x224, 38559 bytes decoded
  (the SNES frame is never scaled up, so a 320 request still yields the
  native 256x224); text reply `GET_FRAME 256x224`.
- `SCREENSHOT` → inline PNG 77604 bytes decoded, plus the text reply
  `D:\Program Files (Game)\Emulator\RetroArch-Win64\screenshots\聖劍傳說3繁體原版-261222-105500.png`.
- Both decoded with intact PNG magic bytes and showed the game's title
  screen (聖劍傳說3繁體原版 loaded).
- With the emulator CONTENTLESS, `GET_FRAME` correctly answers
  `GET_FRAME ERROR no content is running` (`isError: true`), while
  `SCREENSHOT` still returns the display surface (a black frame) — the
  shot path does not depend on loaded content, the frame path does.