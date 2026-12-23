# MENU 選單操作實測

說明 RetroArch 內建 MCP（native/built-in MCP）的 `MENU` tool 之操作方式與實測結果，涵盖選單狀態偵測、開啟、關閉與內容取得。

## 操作介面

`MENU` 透過專案 MCP 的 `retroarch_native_call` 呼叫原生 MCP：

```json
{ "name": "MENU", "arguments": { "action": "show" } }
```

必要參數 `action` 的可選值：`show`、`open`、`close`、`select`、`up`、`down`、`left`、`right`、`a`、`b`、`type`。

選用參數：

- `index`：`select`、`left`、`right`、`a` 作用的項目。
- `from`：清單起始項目（分頁）。
- `text`：`type` 輸入的文字。

## 偵測選單狀態 — `show`

`MENU show` 回傳選單目前顯示的內容；選單關閉時回 `CLOSED`。`show` 純讀取，不改變狀態。

實測：初始 `MENU show` → `CLOSED`（選單為關閉狀態）。

## 開啟選單 — `open`

`MENU open` 開啟選單並回傳開啟後的內容。實測回應（節錄）：

```
MENU Rudra no Hihou (Japan)_Mesen
PATH 歷史 > Rudra no Hihou (Japan)_Mesen
0	繼續
1	重置
2	關閉
3	即時選項	...
4	核心選項	...
...
19	Start Session with Content
SELECTED 3
COUNT 20
```

回應組成：

- **標題行** `MENU <標題>`：目前內容名稱（此處為 Quick Menu）。
- **PATH**：其上的選單階層。
- **rows**：每列 `index \t label \t value`；`value` 為 `...`（開啟子清單）或 `checked`（目前選擇），一般項目為空。
- **SELECTED**：目前選取項目的 index。
- **COUNT**：清單總筆數。

## 關閉選單 — `close`

`MENU close` 關閉選單。實測回應：`CLOSED`。

## 回到上層選單 — `b`

`b` 沿 `PATH` 往上一層：Quick Menu 的上一層是其所属的清單（此處為「歷史」），再按一次即達最上層「主選單」。最上層沒有 `PATH` 行，回應只剩標題、rows、`SELECTED`、`COUNT`。

實測轉換（Quick Menu 起始）：

| 步驟 | 動作 | 回應 |
| :--- | :--- | :--- |
| 1 | `open` | Quick Menu（`PATH 主選單 > 歷史 > ...`） |
| 2 | `b` | 歷史清單（`PATH 主選單 > 歷史`，14 筆） |
| 3 | `b` | 主選單（最上層，無 `PATH`，11 筆） |
| 4 | `close` | `CLOSED` |

每層都以回應本身確認位置：`PATH` 深度逐次減少，達最上層後無 `PATH` 行。

## 左側分頁欄：僅頂層可達

`show` 的 rows 永遠是**作用中的清單**（截圖右側），左側分頁欄（主選單、設定、歷史…）不進 rows。分頁欄只存在於頂層，且路徑因主題而異：

- **Ozone**（本實測所用）：`left` 將焦點移到分頁欄，`up`／`down` 選取分頁，`right` 回到清單。
- **XMB**：頂層以 `left`／`right` 直接切換分頁。

實測（Ozone）：

| 步驟 | 動作 | 回應 |
| :--- | :--- | :--- |
| 1 | `open` | 頂層主選單（右側清單） |
| 2 | `left` | 回應不變（焦點移至分頁欄，rows 仍為右側清單） |
| 3 | `down` | 切換「設定」分頁（rows 變為設定項目） |
| 4 | `close` | `CLOSED` |

非頂層時 `left`／`right` 不切分頁，而是改變選取項的值；要回到分頁層須以 `b` 逐層返回至 `PATH` 消失。

## 狀態轉換實測

| 步驟 | 動作 | 回應 | 確認狀態 |
| :--- | :--- | :--- | :--- |
| 1 | `show` | `CLOSED` | 關閉 |
| 2 | `open` | 選單內容 | 開啟 |
| 3 | `show` | 選單內容 | 開啟（再次確認） |
| 4 | `close` | `CLOSED` | 關閉 |
| 5 | `show` | `CLOSED` | 關閉（再次確認） |

每次轉換後皆以 `show` 再次確認，確保確實開啟或關閉。

## 相關說明

- `MENU` 同時為 NCI（Network Control Interface）的文字指令（`MENU <action> [index] [from <entry>]`），於網路與 stdin 介面可用（依 `tests/cache/docs/mcp-server.md`）。
- `MENU` 標記為 destructive（破壞性）tool：其清單包含 Quit、Close Content 與 Delete。
- `select <index>` 可直接跳至指定項目；`from <entry>` 搭配 `MORE 50` 分頁讀取長清單。
- 原生 MCP 回應另附 `structuredContent`（依 `outputSchema`：`rows`、`title`、`closed`、`path`、`selected`、`count`、`more`、`next` 等欄位），本文實測觀察到的是文字格式回應。
