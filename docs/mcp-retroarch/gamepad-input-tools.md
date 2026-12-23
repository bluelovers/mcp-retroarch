# mcp-retroarch — 手把輸入工具

五支 `retroarch_input_*` 工具橋接到 RetroArch 的 Network Gamepad 接收端（UDP :55400 + player）。該通道為 fire-and-forget，其語意由兩條規則塑造：**Latching**——按鍵與類比狀態持續到明確改變為止；**One Datagram Per Frame**——接收端每個模擬幀、每個玩家最多處理一個佇列中的 datagram。wire format 的 20 字節 datagram 僅承載一個按鍵或一個類比摇桿軸（`struct remote_message`：4 個 int32 加一個 16 位元 state），這就是多按鍵輸入成為事件序列、而非單次同時按壓的原因。完整工具清單見頂層 `README.md`；本文件僅涵蓋這五支輸入工具。

## 五支工具

- **`retroarch_input_press(buttons, player)`**——Latching 指定的按鍵；狀態持續到釋放為止。
- **`retroarch_input_release(buttons, player)`**——釋放指定的按鍵。
- **`retroarch_input_release_all(player)`**——以單一封包歸零該玩家的**全部**輸入（所有按鍵＋兩支類比摇桿）。實作方式為刻意送出尺寸不符的 datagram：接收端讀到尺寸非恰好 `sizeof(struct remote_message)` 的封包時，會清除該玩家的全部狀態。
- **`retroarch_input_set_analog(stick, x, y, player)`**——設定單支類比摇桿的位置；以兩個 datagram 送出（先 X 後 Y），落在連續幀。
- **`retroarch_input_tap(buttons, hold_ms, repeat, player)`**——壓下→維持 `hold_ms` 的 wall-clock 時間→釋放。僅 RUNNING 可用：暫停時幀不會自動流動，因此幀級準確的替代方案是自行組合 press／frame_advance／release。

## 能接受的參數

`press`、`release` 與 `tap` 共用同一形狀：

- `buttons`（required）——字串陣列（`minItems: 1`），RetroPad 名稱大小寫不拘：`b, y, select, start, up, down, left, right, a, x, l, r, l2, r2, l3, r3`（PlayStation 映射：b=Cross、a=Circle、y=Square、x=Triangle）。
- `player`（optional）——0 起始索引，0–20，預設 0。
- `hold_ms`（僅 `tap`，optional）——16–5000，預設 100；wall-clock 毫秒（60fps 下約 6 幀）。低於 50ms 有漏偵測風險。
- `repeat`（僅 `tap`，optional）——最小 1，預設 1；連續執行壓放的次數，次與次之間不另加延遲；搭配 `capture_frame` 時只回傳最後一次後的一個畫面。

`release_all` 僅接受 `player`。`set_analog` 接受 `stick`（enum `left`／`right`）、`x` 與 `y`（各 -32768..32767：-32768=左/上、0=置中、32767=右/下），以及 `player`。

## 組合鍵

API 層接受組合鍵——`buttons` 是陣列，且用戶端會先驗證全部名稱再送出任何一個——但 transport 層並非原子地處理它們。每個按鍵是獨立 datagram，接收端每幀最多處理一個，因此多按鍵呼叫會以跨連續幀的事件序列落地，而非單次同時按壓。需要同幀組合時：先暫停，再讓輸入呼叫與 `retroarch_frame_advance` 交替——暫停時送出的 datagram 會在其後那次 advance 的幀上生效，從而精確控制幀級時序。