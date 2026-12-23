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

## 導覽與確認 action（select / up / down / left / right / a / type）

枚舉中其餘 action 的語意（依 schema 與 `tests/cache/docs/mcp-server.md`，搭配本文各處實測）：

- `select <index>`：直接將選取移到指定項目，等同連按 `down` 多次；實測以 `select 0` 選取「輸入搜尋名稱...」。
- `up`／`down`：在作用清單內上下移動選取；Ozone 頂層分頁欄亦以之作分頁選取。
- `left`／`right`：在清單中改變選取項的值；Ozone 頂層以 `left` 將焦點移到分頁欄、`right` 回到清單，XMB 則於頂層以之作分頁切換（見上節）。`left`、`right`、`a` 三者皆可帶 `index` 直接作用於指定項目（如 `MENU a 3`）。
- `a`：確認，作用於選取項目（或 `index` 指定者）；實測對「輸入搜尋名稱...」按 `a` 開啟鍵盤（`KEYBOARD 搜尋`）。
- `type <text>`：回應鍵盤——整行文字一次輸入並確認；提交後鍵盤關閉，再直接呼叫會回 `no keyboard is open`（見「觸發搜尋」一節）。

## 觸發搜尋

`MENU` 沒有 `search` action（不在 action 枚舉內，見下「未知 action」）。搜尋路徑如下（實測，Ozone）：

1. 頂層 `left`（焦點移至分頁欄）＋`down`×9 到「搜尋」分頁。
2. 「搜尋」分頁的清單：初始為「列表正在初始化...」，其後為兩項——「輸入搜尋名稱...」（index 0，文字入口）與「顯示全部」（index 1）。
3. `select 0` ＋ `a` → 回應含 `KEYBOARD 搜尋`（鍵盤開啟）。
4. `type <文字>` → 執行搜尋，畫面轉為結果頁 `名稱: '<文字>' (n)`；此後鍵盤已關閉，直接再 `type` 會回 `MENU ERROR no keyboard is open: a on an entry that asks for text opens one`。
5. 結果頁的項目為「追加搜尋關鍵字」（其 `a` 開啟「更多關鍵字」次選單，實測顯示「沒有可以設定的選項。」）與「儲存搜尋結果」；`b` 逐層返回（結果頁 → 搜尋清單）。

搜尋對象是資料庫，但該資料庫是什麼尚未驗證。可以確定的是：它**並非**已載入遊戲的資料庫，也**並非**歷史紀錄——實測 `type "Rudra"`（歷史中存在同名內容）與「顯示全部」均為 `(0)`，索引目前無內容。路徑可觸發，但結果取決於此資料庫是否有資料。

## 未知 action

`action` 不在枚舉內時（如 `x`），伺服器於執行前以 JSON-RPC `-32602` 拒絕，錯誤訊息附允許值清單：

```
-32602: Parameter "action" is one of show|open|close|select|up|down|left|right|a|b|type
```

## 關閉後的狀態保留與滑鼠追蹤

實測：`close` 後再 `open`，回到與關閉前相同的層級——狀態與路徑會保留。（該次實測是從頂層主選單關閉的，重開後仍為頂層主選單；層級與路徑會隨關閉時的位置而定，非固定回到頂層。）

測試時亦觀察到無任何移動指令下 SELECTED 漂移（`open` 回報 0，其後 `show` 穩定為 1）。成因：RetroArch 會追蹤滑鼠移動——即使使用者沒有在操作 RetroArch，滑鼠方向也會移動選單選取。因此 SELECTED 與預期不符時，先懷疑滑鼠追蹤，而非狀態保留失敗。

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
