# 連線與內省工具比較 (Connectivity & Introspection Tools)

比較 `src/mcp_retroarch/tools.py` 中「Connectivity & introspection」區段的四個工具：`retroarch_ping`、`retroarch_probe`、`retroarch_get_status`、`retroarch_get_config`。輸出格式取自實際 format 字串；範例中的數值（版本、CRC32 等）為示意。

## 比較

| | `retroarch_ping` | `retroarch_probe` | `retroarch_get_status` | `retroarch_get_config` |
|---|---|---|---|---|
| 定位 | 最小連通性檢查 + 取版本 | 三通道一次體檢 | 讀取執行狀態 | 讀取單一設定鍵 |
| 參數 | 無 | `player`（預設 0，僅影響 gamepad 端口） | 無 | `name`（必填、case-sensitive） |
| 使用通道 | 僅 NCI（`ra.get_version`） | NCI + Network Gamepad + 內建 MCP（`probe_all` 並發） | 僅 NCI（`ra.get_status`） | 僅 NCI（`ra.get_config_param`）；`screenshot_directory` 有特例分支 |
| 回傳形狀 | 單行 `OK — RetroArch {v}` | 多行分層報告（`format_probe_report`） | 4 行 `State` / `System` / `Game` / `CRC32`，或單行 `No content loaded` | 單行 `{name} = {v}`；`screenshot_directory` 為多行推導說明 |
| 失敗行為 | 例外直接向上拋出 | **不拋例外**——每通道以狀態標籤 + detail 呈現 | 例外向上拋出（menu 的 contentless 不算失敗） | 一般鍵例外向上拋出；`screenshot_directory` 特例自行降級不拋 |

## 關係

- `retroarch_ping` 是 `retroarch_probe` 的單通道子集：兩者對 NCI 發出同一個 `VERSION` 查詢，probe 的 NCI detail 內含版本資訊。
- `retroarch_get_status` 與 `retroarch_get_config` 純粹查詢資料，不驗證連通性；失敗一律以例外形式回報。
- `retroarch_probe` 是四者中唯一把失敗「資料化」的工具——通道故障以 `closed` / `open_unauthorized` / `open_error` 標籤呈現在回覆內，而非拋出例外。

## 輸出範例 (Output Examples)

### retroarch_ping

```text
OK — RetroArch 1.21.0
```

### retroarch_probe

`player=0`、三通道全通時：

```text
RetroArch channel probe — 3/3 open:
  [open] NCI UDP — udp 127.0.0.1:55355
      VERSION: RetroArch 1.21.0
  [open] Network Gamepad UDP — udp 127.0.0.1:55400
      the port accepted the probe datagram
  [open] Built-in MCP HTTP — http 127.0.0.1:55357
      HTTP 200 — bearer token accepted
```

首行為開放通道數摘要（`open` 計數僅含 `ChannelStatus.OPEN`）；通道故障時摘要數字下降，例如 `RetroArch channel probe — 1/3 open:`。gamepad 探測的副作用（會將該 player 已 latch 的輸入歸零）記載於工具描述，不重複出現在回覆內。

通道故障時狀態標籤變化（詳見 `mcp_retroarch/probe.py` 的 `ChannelStatus`），失敗 detail 會以「錯誤 — 修正指引」形式附帶對應設定：

- `[closed]` — 連線被拒、逾時或無人監聽；detail 附該通道的啟用設定：NCI 為 `network_cmd_enable`、Gamepad 為 `network_remote_enable` + `network_remote_enable_user_p<N+1>`、內建 MCP 為 `mcp_server_enable`。
- `[open_unauthorized]` — HTTP 401：端口開著，僅 credential 被拒；detail 附 `RETROARCH_MCP_TOKEN` 缺失或不匹配的修正指引。
- `[open_error]` — 其他非 2xx 狀態碼。

### retroarch_get_status

載入內容時：

```text
State:  running
System: SNES
Game:   Super Mario World
CRC32:  8A1F2C3D
```

menu 無內容時：

```text
No content loaded
```

### retroarch_get_config

一般白名單鍵：

```text
video_driver = d3d11
```

`screenshot_directory` 特例（NCI 白名單不含此鍵，走推導回覆）有三種可能：

```text
screenshot_directory = D:/RetroArch/screenshots
```

```text
screenshot_directory is not exposed by the NCI whitelist — derived candidate path(s) from the install-root sibling convention (not NCI-confirmed; check the GUI for the definitive value):
  D:/RetroArch-Win64/screenshots
```

```text
screenshot_directory is not exposed by the NCI whitelist and no derivable path anchor (system_directory / savefile_directory / savestate_directory / log_dir) is available — check RetroArch's GUI (Settings → Directory → Screenshots).
```

白名單外的一般鍵：由 client 拋例外（工具層錯誤回覆），不走上述格式。
