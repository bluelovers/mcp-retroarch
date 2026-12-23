# 原生 MCP 與 NCI 對照

RetroArch 的原生 MCP 與 NCI 是**同一份 RetroArch 狀態的兩個窗口**：MCP 的每個 tool 都是一條 NCI 指令，差別在 MCP 於其上加了適用於 MCP 協議的設計。本專案 MCP 的 `register_tools` 亦把 tool 轉譯到這兩個後端。

| | NCI | 原生 MCP |
| --- | --- | --- |
| 傳輸 | UDP 文字指令，`127.0.0.1:55355` | HTTP `127.0.0.1:55357/mcp`（`Authorization: Bearer <token>`）；或 `--mcp-stdio`（stdin/stdout 每行一個 JSON，無 token，stdout 專供 MCP、日誌走 stderr） |
| 請求 | 指令行（本專案以 `RetroArchClient.query()` 送出） | JSON-RPC `tools/call`，參數具名 |
| 回應 | `<NAME> ...`／`<NAME> ERROR <reason>` 文字行 | JSON-RPC result：`content` 文字與 NCI 行相同，另可帶 `structuredContent` 與 image content |

## 底層指令相通

- **tool 即指令**：tool 以指令名命名（`GET_STATUS`、`STATE`、`SCREENSHOT`），回應即該指令的回答；無回答的指令報 `Done.`。
- **家族 tool**：`REINIT`、`STATE`、`REPLAY`、`CORE`、`INPUT`、`OPTION`、`CORE_OPTION` 各代表一族指令——`STATE load 3` 即 `LOAD_STATE_SLOT 3`、`REPLAY seek 600` 即 `SEEK_REPLAY 600`、`CORE load <path>` 即 `LOAD_CORE <path>`、`INPUT set 1 a 1` 即 `SET_INPUT 1 a 1`、`OPTION show pause` 即 `GET_OPTION pause`。家族 tool 以自身名稱回答（`STATE load 3`、`REINIT audio`），以原名送出的指令則照原樣回答。
- **失敗判定同源**：是否失敗由指令自己的 `ERROR` 字決定，不從文字猜——遊戲名稱含 `ERROR` 不算失敗，回應文字沒提失敗仍是失敗。
- **指令面大於 tool 面**：`HELP`、`VERSION`、切換類熱鍵、`GET_CONFIG_PARAM`、`READ_CORE_RAM`／`WRITE_CORE_RAM`、`SAVE_FILES`／`LOAD_FILES` 不是 tool（`tools/list` 已列前者，其餘由其他 tool 承擔或與遊玩無關）。逐步取值的熱鍵（`STATE_SLOT_PLUS`、`NEXT_REPLAY_CHECKPOINT`、`PLAY_REPLAY`）不開放為 tool——直接取值的 `STATE save`、`REPLAY seek`、`REPLAY play` 才是程式用的介面；`DISK` 為例外，換碟是遊玩的一部分，以單一 tool 承載。所有指令在 NCI 與 stdin 介面仍是可直接輸入的指令。

## MCP 協議層新增的設計

- **具名型別參數與執行前驗證**：參數具名、標型別與必要與否；缺必要參數、型別不符、工具不收的參數、超出枚舉的值、傳入 `true`／`false`／`null`／物件／陣列，在任何指令執行前以 JSON-RPC invalid params（`-32602`）拒絕——拼錯的參數不會被丟掉後照跑。舊版單一 `argument` 字串仍相容，持有快取 tool 清單的 client 可繼續運作。
- **結構化列（`structuredContent` + `outputSchema`）**：tab 分隔的列型回應在文字旁另給 `structuredContent`，client 不必自行切欄；各 tool 以 `outputSchema` 宣告欄位，欄位皆為字串。**文字本體不變**——只讀文字的 client 看到的與從前完全一樣。
- **圖片區塊（image content）**：`SCREENSHOT` 除路徑文字外直接附上 PNG 圖片（上限 4 MiB）；`GET_FRAME [size]` 只回圖片、不寫任何檔案（無檔案、無歷史、無通知）。圖片是 MCP 獨有的承載：line 介面沒有圖片，`GET_FRAME` 在其上被拒並指向 `SCREENSHOT`。
- **失敗以 `isError` 標記**：工具失敗回 `<NAME> ERROR <reason>` 文字並標 `isError`；JSON-RPC `error` 只保留給伺服器根本無法執行的請求（未知 tool、invalid params、壞 JSON）。
- **握手與提示**：`initialize` 的 `instructions` 說明各 tool 如何協作完成一場遊戲（client 向模型展示一次即可）；每個 tool 有供人閱讀的 `title`；read-only／destructive 提示讓 client 決定是否先詢問。
- **傳輸與請求限制**：HTTP 僅服務 `POST /mcp` 與 `POST /`，請求（標頭＋本文）上限 64 KiB、超出回 `413`；stdio 一行逾 64 KiB 回解析錯誤；批次請求（batch request）一律拒絕。
- **協議版次**：HTTP 依每請求的 `MCP-Protocol-Version` 標頭，stdio 依 `initialize` 約定且該 session 有效；`structuredContent` 自 2025-06-18 版次起提供，2025-03-26 的 client 拿不到它。

## 回傳資料差異

| 面向 | NCI | 原生 MCP |
| --- | --- | --- |
| 成功回應 | `<NAME> ...` 文字行 | `content` 文字與 NCI 行相同，另可帶 `structuredContent` |
| 列型回應 | tab 分隔文字，client 自行切欄 | 文字不變＋`structuredContent` rows＋`outputSchema` 欄位宣告 |
| 回應尾綴的數值 | 文字行的一部分（`RUN_FRAMES 3`、`NEXT 48`） | `structuredContent` 的獨立欄位（`frames`、`next`、`more`、`truncated`…） |
| 圖片 | 無（`GET_FRAME` 被拒，指向 `SCREENSHOT`） | image content：`SCREENSHOT` 附 PNG、`GET_FRAME` 只回圖 |
| 指令失敗 | `<NAME> ERROR <reason>` 行 | 同樣文字＋`isError: true` |
| 參數錯誤 | 執行後的指令錯誤（如 `STATE ERROR one of save\|load\|checkpoint\|rollback\|rewind`） | 執行前的 JSON-RPC `-32602` |
| 幀上限 | `PRESS` 上限 600 幀；`RUN_FRAMES` 保留完整十分鐘 | 單一請求最多九秒的幀（60fps 540、50fps 450，絕不超過 600），因回應等待上限為十秒 |

補充：

- `GET_LOG` 例外：其 `structuredContent` 只有尾綴欄位（如 `{"next": 482}`），不含列——日誌本身即其列，再傳一次會把整頁傳兩倍。
- `GET_STATUS` 與 `READ_CORE_MEMORY` 將單行拆成自身欄位（如 `{"state": "PLAYING", ...}`、`{"address": "1000", "bytes": "AA 0F 10"}`）。

## 參照

- `tests/cache/docs/mcp-server.md`：原生 MCP 伺服器文件快取（本文主要來源）。
- `tests/cache/retroarch_nci_commands.json`：NCI 指令面（wire 參數與回應形狀）。
- `docs/tools-mapping-zh.md`：原生 MCP 與本專案 MCP 工具的對應。
