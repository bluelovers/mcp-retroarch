# 原生 MCP 工具與專案 MCP 工具對應表

> 兩份工具表面（tool surface）的來源：
> - **原生工具（30 個）**：RetroArch 內建 MCP server（`http://127.0.0.1:55357/mcp`）
>   的 `tools/list` 實際回應，中文說明見 [tools-zh.md](./tools-zh.md)。
> - **專案工具（27 個）**：`src/mcp_retroarch/tools.py` 的 `TOOLS` 清單——專案自身的
>   MCP server，走三條通道：NCI（UDP 55355）、Network Gamepad（UDP 55400）、
>   內建 MCP HTTP 橋接。
>
> 兩者並非一一對應：專案將原生表面整體視為動態穿透（dynamic passthrough，
> `retroarch_native_list_tools` / `retroarch_native_call`），並未為每個原生工具手寫
> 對應品；策展（curated）的 `retroarch_*` 工具大多走 NCI / Network Gamepad 通道，
> 僅部分與原生表面重疊。以下依對應強度分類。

## 相對應的工具

| 原生工具 | 專案對應 | 差異 |
| --- | --- | --- |
| `GET_STATUS` | `retroarch_get_status` | 原生走 HTTP；專案走 NCI UDP。語意相同（執行狀態／系統／遊戲名），專案另回傳 CRC32。 |
| `SCREENSHOT` | `retroarch_screenshot` ＋ `retroarch_screenshot_result` | 原生直接回傳內嵌 PNG；專案為兩步驟：先取得 capture ID，再憑 ID 取 PNG（掃描本地截圖目錄，±3 秒視窗）。 |
| `SHOW_MSG` | `retroarch_show_message` | 語意相同（OSD 單行訊息）。 |
| `RESET` | `retroarch_reset` | 語意相同（軟重設）。 |
| `STATE` | `retroarch_save_state_current`、`retroarch_load_state_current`、`retroarch_load_state_slot`、`retroarch_state_slot_plus`、`retroarch_state_slot_minus` | 原生為單一工具，以 `action` 分支（save/load/checkpoint/rollback/rewind）；專案拆為五個 NCI 工具，僅涵蓋存檔格存取——`checkpoint` / `rollback` / `rewind` 分支無專案對應。 |
| `INPUT`、`PRESS` | `retroarch_input_press`、`retroarch_input_release`、`retroarch_input_release_all`、`retroarch_input_set_analog`、`retroarch_input_tap`、`retroarch_input_sequence`、`retroarch_press_sequence` | 原生為幀精確（`PRESS` 以幀數計）；專案走 Network Gamepad UDP 即時閂鎖（latching），`input_tap` 與 `input_sequence` 以真實時間（毫秒）計，非幀數。例外是 `press_sequence`——以幀數走 `PRESS` 通道。 |
| `RUN_FRAMES`（弱） | `retroarch_frame_advance` | 原生單次可前進 N 幀（上限 540 幀／9 秒）；專案僅單步一幀。 |
| `GET_FRAME` | `retroarch_get_frame` | 兩者皆回傳目前畫面的內嵌 PNG；封裝版先走內建 GET_FRAME，失敗回落 NCI 截圖（3 秒視窗），兩者皆無時拋錯。 |
| （無專用工具） | `retroarch_pause_toggle`（弱） | 原生無專用暫停工具；最接近者為 `OPTION`（`action=set`、`option=pause`、`state=on/off`），走一般選項介面。 |
| `READ_CORE_MEMORY` | `retroarch_read_memory` | 兩者皆讀核心系統記憶體映射（core system memory map）。原生位址為十六進位字串（支援 `high:low`、`& 0x40` 等組合寫法）；專案為整數位址。 |
| `WRITE_CORE_MEMORY` | `retroarch_write_memory` | 同上；原生 `bytes` 為十六進位字串，專案為整數陣列（0–255）。 |

## 原生獨有工具（無專案對應，19 個）

`SET_SHADER`、`GET_LOG`、`RUN_UNTIL`、`STEPS`、`WATCH`、`LIST_CORES`、
`LIST_PLAYLISTS`、`GET_PLAYLIST`、`GET_MEMORY_MAP`、`REPLAY`、`OPTION`、`CORE_OPTION`、
`CORE`、`LOAD_CONTENT`、`CLOSE_CONTENT`、`REINIT`、`MENU`、`DISK`、`QUIT`

其中幾個值得注意、可經 `retroarch_native_call` 補足的能力：

- `RUN_UNTIL` / `STEPS` / `WATCH`：幀級條件執行與記憶體監控——專案輸入工具為即時導向，無幀精確腳本能力。
- `LOAD_CONTENT` / `CLOSE_CONTENT` / `CORE` / `LIST_CORES` / `LIST_PLAYLISTS` / `GET_PLAYLIST`：內容與核心生命週期管理——專案皆無。
- `GET_MEMORY_MAP`：專案的記憶體讀取使用已知位址（如 SNES WRAM `0x7E0000`），無列舉核心記憶體映射的工具。

## 專案獨有工具（無原生對應，7 個）

| 專案工具 | 理由 |
| --- | --- |
| `retroarch_ping` | NCI 連通檢查；原生 HTTP 通道無對應（三通道併測另有 `retroarch_probe`）。 |
| `retroarch_probe` | NCI / Network Gamepad / 內建 MCP HTTP 三通道同時偵測。 |
| `retroarch_get_config` | 讀取白名單內的 retroarch.cfg 鍵；原生表面無讀取設定的工具。 |
| `retroarch_read_ram`、`retroarch_write_ram` | CHEEVOS（成就）位址空間；原生記憶體映射不含此空間。 |
| `retroarch_native_list_tools`、`retroarch_native_call` | 動態橋接：原生表面（30 個工具）的原樣穿透；`retroarch_native_call` 的描述建議有策展工具可優先使用時改用之。 |

## 備註

- 原生表面以伺服器為唯一來源（source of truth），工具集可能隨 build 而變
  （`capabilities.md` 記錄 32 個，2026-12-22 實際量測為 30 個）；本表對應關係以該日
  量測為準。
- 位址空間不互通：專案的 `*_memory`（核心系統記憶體映射）與 `*_ram`（CHEEVOS）和原生
  `READ_CORE_MEMORY` / `GET_MEMORY_MAP` 的位址語意不同，同一十六進位位址不必然指向相同記憶體。