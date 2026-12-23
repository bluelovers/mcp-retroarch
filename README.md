# mcp-retroarch

MCP server for RetroArch — memory r/w, save states, screenshots, pause/frame-advance/reset via the
[Network Control Interface](https://docs.libretro.com/development/retroarch/network-control-interface/),
plus gamepad input via the Network RetroPad protocol (UDP).

> Inspired by [dmang-dev/mcp-retroarch](https://github.com/dmang-dev/mcp-retroarch).
> Rewritten in Python to eliminate the npm git-install reliability issues that
> plagued the original TypeScript distribution (`npm install -g github:...` produces
> a broken symlink on most systems due to a known npm bug). `uv tool install git+...`
> handles this correctly.

## Requirements

- Python 3.13
- [RetroArch](https://www.retroarch.com/) with:
  - **Network Commands** enabled for NCI tools (memory, save states, screenshots, emulator control)
  - **Network Gamepad** enabled for input tools

Nightly builds (required for the built-in MCP server bridge):

- All platforms: https://buildbot.libretro.com/nightly/
- Windows x86_64: https://buildbot.libretro.com/nightly/windows/x86_64/

## Install

```bash
# Install as a persistent uv tool (recommended)
uv tool install git+https://github.com/pythoninthegrass/mcp-retroarch

# Or run ephemerally without installing
uvx --from git+https://github.com/pythoninthegrass/mcp-retroarch mcp-retroarch
```

## RetroArch configuration

### Network Commands (NCI — required for most tools)

In `retroarch.cfg` or via **Settings → Network → Network Commands**:

```cfg
network_cmd_enable = "true"
network_cmd_port = "55355"
```

### Network Gamepad (required for input tools)

In `retroarch.cfg` or via **Settings → Input → Network Gamepad**:

```cfg
network_remote_enable = "true"
network_remote_base_port = "55400"

# Enable per player (p1 through p16)
network_remote_enable_user_p1 = "true"
```

### Disable auto-pause on focus loss (required for input tools)

RetroArch pauses the game when the window loses focus by default, so gamepad
input sent while unfocused is applied to a paused game and has no effect.
Disable both auto-pause options in `retroarch.cfg`:

```cfg
# Keep the game running when the RetroArch window loses focus
pause_nonactive = "false"

# Keep the game running when a player disconnects
pause_on_disconnect = "false"
```

## Client configuration

### Claude Desktop

`~/Library/Application Support/Claude/claude_desktop_config.json` (macOS) or
`%APPDATA%\Claude\claude_desktop_config.json` (Windows):

```json
{
  "mcpServers": {
    "retroarch": {
      "command": "uvx",
      "args": [
        "--from",
        "git+https://github.com/pythoninthegrass/mcp-retroarch",
        "mcp-retroarch"
      ]
    }
  }
}
```

If installed via `uv tool install`:

```json
{
  "mcpServers": {
    "retroarch": {
      "command": "mcp-retroarch"
    }
  }
}
```

If running from local source:

```json
{
  "mcpServers": {
    "retroarch": {
      "command": "uv",
      "args": [
        "run",
        "--directory",
        "/path/to/mcp-retroarch",
        "mcp-retroarch"
      ]
    }
  }
}
```

Add `"--no-sync"` after `"run"` to skip dependency sync checks on startup. On Windows, use forward slashes (e.g. `D:/path/to/mcp-retroarch`) to avoid escaping backslashes.

## Environment variables

| Variable | Default | Description |
|---|---|---|
| `RETROARCH_HOST` | `127.0.0.1` | RetroArch host for all three channels (NCI, RetroPad, built-in MCP server) |
| `RETROARCH_PORT` | `55355` | NCI UDP port (`network_cmd_port`) |
| `RETROARCH_RETROPAD_HOST` | `$RETROARCH_HOST` | Override host for Network Gamepad only |
| `RETROARCH_RETROPAD_BASE_PORT` | `55400` | Base port for Network Gamepad (`network_remote_base_port`); player N listens at base + N |
| `RETROARCH_NATIVE_MCP_HOST` | `$RETROARCH_HOST` | Override host for the built-in MCP server (HTTP) only |
| `RETROARCH_NATIVE_MCP_PORT` | `55357` | TCP port for the built-in MCP server (`mcp_server_port`) |
| `RETROARCH_MCP_TOKEN` | (unset) | Bearer token for the built-in MCP server — RetroArch generates it on first start; unset means the server answers HTTP 401 (`retroarch_probe` reports that channel as `open_unauthorized`) |
| `RETROARCH_SCREENSHOT_ID_CACHE_LIMIT` | `50` | Max screenshot capture IDs kept in the server's LRU cache (`retroarch_screenshot` → `retroarch_screenshot_result`) |

## Tools

### Connectivity & introspection

| Tool | Description |
|---|---|
| `retroarch_ping` | Verify NCI connectivity; returns RetroArch version |
| `retroarch_probe` | Probe all three channels (NCI UDP / Network Gamepad UDP / built-in MCP HTTP) with semantic per-channel status — distinguishes open, open-but-unauthorized (HTTP 401), and closed |
| `retroarch_get_status` | Report playing/paused state, loaded system, game, and CRC32 |
| `retroarch_get_config` | Read a single RetroArch config parameter by name |

### Memory

| Tool | Description |
|---|---|
| `retroarch_read_memory` | Read bytes via the libretro system memory map (preferred) |
| `retroarch_read_ram` | Read bytes via the CHEEVOS address space (fallback) |
| `retroarch_write_memory` | Write bytes via the libretro system memory map |
| `retroarch_write_ram` | Write bytes via the CHEEVOS address space (no acknowledgement) |

### Emulator control

| Tool | Description |
|---|---|
| `retroarch_pause_toggle` | Toggle pause/unpause |
| `retroarch_frame_advance` | Step one frame (paused only) |
| `retroarch_press_sequence` | Run an ordered sequence of frame-exact button holds via PRESS (works paused) |
| `retroarch_get_frame` | Return the current frame as one inline PNG (built-in GET_FRAME, NCI fallback) |
| `retroarch_reset` | Soft-reset the loaded game |
| `retroarch_screenshot` | Save a screenshot to RetroArch's screenshot directory |
| `retroarch_show_message` | Display an OSD notification on the RetroArch window |

### Save states

| Tool | Description |
|---|---|
| `retroarch_save_state_current` | Save to currently-selected slot |
| `retroarch_load_state_current` | Load from currently-selected slot |
| `retroarch_load_state_slot` | Load from an explicit slot number (does not change the current-slot pointer) |
| `retroarch_state_slot_plus` | Increment current slot pointer |
| `retroarch_state_slot_minus` | Decrement current slot pointer |

### Gamepad input (Network RetroPad)

| Tool | Description |
|---|---|
| `retroarch_input_press` | Latch one or more buttons down |
| `retroarch_input_release` | Release one or more buttons |
| `retroarch_input_release_all` | Zero all buttons and analog sticks in one packet |
| `retroarch_input_set_analog` | Set an analog stick's X/Y position |
| `retroarch_input_tap` | Press, hold for a duration, then release (everyday input) |
| `retroarch_input_sequence` | Run an ordered sequence of timed taps; per-step and whole-sequence repeat |

Valid RetroPad button names: `b`, `y`, `select`, `start`, `up`, `down`, `left`, `right`, `a`, `x`, `l`, `r`, `l2`, `r2`, `l3`, `r3`.

On PlayStation cores: `b`=Cross, `a`=Circle, `y`=Square, `x`=Triangle.

### Built-in MCP server bridge (nightly builds)

RetroArch's nightly Windows builds ship a built-in MCP server (Settings > Network > MCP Server, TCP port 55357) that exposes every network command as an MCP tool of its own. The bridge tools below proxy that dynamic surface as-is:

| Tool | Description |
|---|---|
| `retroarch_native_list_tools` | List the built-in MCP server's tool surface (names, descriptions, inputSchemas) |
| `retroarch_native_call` | Invoke one built-in MCP server tool by name with an arguments object |

Both require the bearer token via `RETROARCH_MCP_TOKEN` (see the environment variables table); without it the server answers HTTP 401.

See [`docs/RECIPES.md`](docs/RECIPES.md) for usage patterns.

## Development

```bash
# Install with dev dependencies
uv sync

# Run tests
uv run pytest

# Format and lint
uv run ruff format .
uv run ruff check .
```

## Docker

```bash
docker build -t mcp-retroarch .
docker run --rm -i \
  -e RETROARCH_HOST=host.docker.internal \
  mcp-retroarch
```

## License

MIT — see [LICENSE](LICENSE).
