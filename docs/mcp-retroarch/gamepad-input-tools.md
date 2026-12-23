# mcp-retroarch — 手把輸入工具

六支 `retroarch_input_*` 工具橋接到 RetroArch 的 Network Gamepad 接收端（UDP :55400 + player）。該通道為 fire-and-forget，其語意由兩條規則塑造：**Latching**——按鍵與類比狀態持續到明確改變為止；**One Datagram Per Frame**——接收端每個模擬幀、每個玩家最多處理一個佇列中的 datagram。wire format 的 20 字節 datagram 僅承載一個按鍵或一個類比摇桿軸（`struct remote_message`：4 個 int32 加一個 16 位元 state），這就是多按鍵輸入成為事件序列、而非單次同時按壓的原因。完整工具清單見頂層 `README.md`；本文件涵蓋這六支輸入工具，以及幀精確、走 `PRESS` 通道的 `retroarch_press_sequence`。

## 工具

- **`retroarch_input_press(buttons, player)`**——Latching 指定的按鍵；狀態持續到釋放為止。
- **`retroarch_input_release(buttons, player)`**——釋放指定的按鍵。
- **`retroarch_input_release_all(player)`**——以單一封包歸零該玩家的**全部**輸入（所有按鍵＋兩支類比摇桿）。實作方式為刻意送出尺寸不符的 datagram：接收端讀到尺寸非恰好 `sizeof(struct remote_message)` 的封包時，會清除該玩家的全部狀態。
- **`retroarch_input_set_analog(stick, x, y, player)`**——設定單支類比摇桿的位置；以兩個 datagram 送出（先 X 後 Y），落在連續幀。
- **`retroarch_input_tap(buttons, hold_ms, repeat, player)`**——壓下→維持 `hold_ms` 的 wall-clock 時間→釋放。僅 RUNNING 可用：暫停時幀不會自動流動，因此幀級準確的替代方案是自行組合 press／frame_advance／release。
- **`retroarch_input_sequence(steps, repeat, player)`**——依序執行多個 tap 步驟：每步壓下→維持 `hold_ms`→釋放，步驟各自可 `repeat`，整段再 `repeat`。語意與 `tap` 相同（wall-clock、僅 RUNNING），適合「上×2、左×2 一組做兩次」這類序列。
- **`retroarch_press_sequence(steps, repeat, player)`**——幀精確版：每步經 `PRESS` 將按鈕一起按住 `frames` 幀後放開，暫停中亦可執行。走 NCI／內建 MCP 的 `PRESS` 通道（非 Network Gamepad），總幀數須低於用戶端逾時（預設 5s、60fps 約 300 幀）。

## 能接受的參數

`press`、`release` 與 `tap` 共用同一形狀：

- `buttons`（required）——字串陣列（`minItems: 1`），RetroPad 名稱大小寫不拘：`b, y, select, start, up, down, left, right, a, x, l, r, l2, r2, l3, r3`（PlayStation 映射：b=Cross、a=Circle、y=Square、x=Triangle）。
- `player`（optional）——0 起始索引，0–20，預設 0。
- `hold_ms`（僅 `tap`，optional）——16–5000，預設 100；wall-clock 毫秒（60fps 下約 6 幀）。低於 50ms 有漏偵測風險。
- `advance_frames`（所有輸入工具，optional）——輸入完成後經內建 MCP 的 `RUN_FRAMES` 跑 N 幀（無總上限；單次請求上限 540 幀，超出會分多次呼叫），再取 `capture_frame`，讓畫面先反應完輸入（如移動結束）才截圖，避免抓到仍在移動的瞬間。`RUN_FRAMES` 結束時為暫停狀態：預設會先讀取進入前狀態，先前為執行中者自動恢復執行。
- `keep_paused`（optional）——與 `advance_frames` 併用：停用自動恢復，不偵測狀態也不還原，呼叫結束時保持暫停，回傳訊息會標示已暫停、需自行呼叫 `retroarch_pause_toggle` 繼續；單獨使用無效。
- `repeat`（僅 `tap`，optional）——最小 1，預設 1；連續執行壓放的次數，次與次之間不另加延遲；搭配 `capture_frame` 時只回傳最後一次後的一個畫面。

`release_all` 僅接受 `player`。`set_analog` 接受 `stick`（enum `left`／`right`）、`x` 與 `y`（各 -32768..32767：-32768=左/上、0=置中、32767=右/下），以及 `player`。

兩個 `sequence` 共用 `steps` 與 `repeat`：

- `steps`（required）——有序步驟陣列（`minItems: 1`）；每步必填 `buttons`，可帶 `repeat`（逐步重複，預設 1）與各自的長度欄位：`input_sequence` 為 `hold_ms`（預設 100），`press_sequence` 為 `frames`（預設 1）。`input_sequence` 每步另可帶 `advance_frames`——該步的 tap 全部結束後各自快進 N 幀再進下一步，快進後回到執行中（步驟層不偵測狀態；`keep_paused` 僅作用於呼叫層的 `advance_frames`）。
- `repeat`（optional，預設 1）——整段序列的重複次數。所有步驟的按鍵名稱會先一次性解析驗證，任何一步拼錯都在送出任何輸入前失敗。

## 組合鍵

API 層接受組合鍵——`buttons` 是陣列，且用戶端會先驗證全部名稱再送出任何一個——但 transport 層並非原子地處理它們。每個按鍵是獨立 datagram，接收端每幀最多處理一個，因此多按鍵呼叫會以跨連續幀的事件序列落地，而非單次同時按壓。需要同幀組合時：先暫停，再讓輸入呼叫與 `retroarch_frame_advance` 交替——暫停時送出的 datagram 會在其後那次 advance 的幀上生效，從而精確控制幀級時序。

`retroarch_press_sequence` 是例外：其步驟經 `PRESS` 一次按住，組合鍵在該步驟的 `frames` 幀內同時生效。