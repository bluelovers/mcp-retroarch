# RetroArch 內建 MCP Server 工具清單

> 本文件為工具清單之中文版，內容取自 2026-12-22 實際連接
> `http://127.0.0.1:55357/mcp` 之 `tools/list` 回應，共 **30 個工具**，
> 每個工具對應一個網路命令（network command）。
>
> 傳輸格式（Streamable HTTP、JSON-RPC 2.0、無狀態協定修訂 2026-07-28）
> 與啟用方式（Settings > Network > MCP Server）見
> [capabilities.md](./capabilities.md) 與
> [http-request-format.md](./http-request-format.md)。
>
> 註：`capabilities.md` 記錄 32 個工具（不同 build 的快照）；本文件以實際
> 連接量測的 30 個為準。參數型別與必填性以伺服器 `inputSchema` 為唯一來源
> （source of truth），本文件僅為中文摘要。

## 內容與核心管理

### LOAD_CONTENT

以核心載入內容；`core` 為 `DETECT` 或留空時，自動選擇支援該內容的核心。

- `core`（字串，選填）：核心路徑，如 `LIST_CORES` 與 `GET_PLAYLIST` 所提供；`DETECT` 自動選擇。
- `content`（字串，必填）：內容路徑，如 `GET_PLAYLIST` 所提供。
- `paused`（`on`/`off`，選填）：`on` 時載入後暫停。核心僅運行了一兩幀，遊戲可能尚未完成 RAM 初始化。

### RESET

重設執行中的內容。

- `paused`（`on`/`off`，選填）：`on` 時重設後、於運行任何幀之前暫停；遊戲尚未初始化其 RAM。

### CLOSE_CONTENT

關閉執行中的內容。無參數。

### CORE

載入核心函式庫、無內容啟動或卸載核心。

- `action`（`load`/`start`/`unload`，必填）：`unload` 同時關閉內容。
- `core`（字串，選填）：`load` 所需路徑，如 `LIST_CORES` 所提供。

### LIST_CORES

列出已安裝核心：名稱，以及 `LOAD_CONTENT` 所需的路徑。

- `content`（字串，選填）：僅回傳支援此內容路徑的核心。

## 播放與執行控制

### GET_STATUS

回傳目前狀態：`PLAYING`、`PAUSED` 或 `CONTENTLESS`，並附系統與內容檔名。無參數。

### RUN_FRAMES

暫停並前進內容若干幀，結束後保持暫停。單次請求最多運行九秒的幀數（60fps 下 540 幀），`PRESS`、`RUN_UNTIL` 與 `STEPS` 相同。

- `count`（整數，必填）：要運行的幀數；要運行更多幀請再次呼叫。

### PRESS

按住按鈕若干幀後放開；給定 `until` 時則繼續運行至條件成立。`INPUT` 按住的狀態維持不變。回傳 `WATCH` 監控的值；結束後保持暫停。

- `player`（整數，必填）：玩家編號，從 1 起。
- `control`（字串，必填）：按鈕，以 `INPUT` 的名稱表示，以 `+` 連接，如 `"right+a"` 為邊跑邊跳。
- `frames`（整數，必填）：按住幀數：輕點（tap）為 2 至 4。press 之後會先放開一幀。
- `until`（字串，選填）：之後運行至此條件成立，語法同 `RUN_UNTIL`：如 `"1d == 0"` 表示降落地點。

### RUN_UNTIL

運行至記憶體符合條件。回傳 `met` 或 `waiting`（請再呼叫），附已運行幀數、`WATCH` 監控值與條件值。

- `address`（字串，必填）：十六進位，如 `GET_MEMORY_MAP` 所提供；`high:low`（`6d:86`）將兩讀為一個值；其後接 `& 0x40` 僅比較該位元；`485 - 47e` 為前減後、有號比較。
- `condition`（`==`/`!=`/`<`/`>`/`<=`/`>=`，必填）：與值的比較方式。
- `value`（整數，必填）：0 至 255，`high:low` 時為 65535；差值為 -255 或 -65535。
- `frames`（整數，選填）：最多等待的幀數；留空時為單次請求的九秒。

### STEPS

於單次請求中播放一段，或加入佇列於非暫停狀態續播。回傳結束方式與 `WATCH` 監控值。

- `steps`（字串，必填）：依序以 `;` 區隔：`run <frames>`、`press <player> <controls> <frames>`、`until <condition>`（語法同 `RUN_UNTIL`）、`checkpoint`，以及最多四個 `stop <condition>` 終止條件，如 `"until 86 >= 200; press 1 a 20; until 1d == 0; stop e == 11"`。最多 32 段。press 之後會先放開一幀。`stop` 僅在條件開始成立時終止，而非已成立之處。
- `queue`（`on`/`off`，選填）：`on` 時立即回傳，於已佇列項目之後運行，全部完成後暫停（`idle`：距上次經過的毫秒數）。佇列清單結束後，下一次回應會告知方式（`previous`），且佇列中的呼叫會丟棄其 steps（`discarded`）。空 `steps` 為查詢；未佇列的呼叫會結束佇列。

### STATE

將狀態存至存檔格（slot），或讀取其內容；於記憶體中保留 checkpoint 並 rollback 至其；或倒帶若干秒。

- `action`（`save`/`load`/`checkpoint`/`rollback`/`rewind`，必填）：`checkpoint` 將狀態保留於記憶體直到內容關閉；`rollback` 回到該處，為失誤後的快速重試；`rewind` 透過倒帶緩衝區（rewind buffer）回退若干秒，由 `OPTION` 的 rewind 選項開啟。
- `slot`（整數，選填）：供 `save` 與 `load` 使用。
- `seconds`（整數，選填）：供 `rewind` 使用：回退秒數。

### REPLAY

播放、跳轉、錄製、停止或 checkpoint replay。

- `action`（`play`/`seek`/`record`/`halt`/`checkpoint`，必填）：`seek` 將播放中的 replay 移至某幀；`record` 使用目前存檔格；`checkpoint` 標記錄製中的那一個。
- `number`（整數，選填）：要播放的存檔格，或要跳轉的幀。

### INPUT

按住玩家自身輸入的 RetroPad 按鈕或搖桿軸，直至重新設定或釋放；或顯示目前按住的狀態。核心收到的正是所按住的內容：不會清理互斥按鍵，也不轉換十字鍵；netplay 時玩家為本機玩家。回傳玩家、按鈕與軸，以 tab 區隔；無按住時為 `none`。

- `action`（`set`/`release`/`show`，必填）：`set` 按住或放開控制；`release` 釋放該玩家按住的全部；`show` 讀取目前狀態。
- `player`（整數，選填）：從 1 起。留空時 `release` 釋放所有玩家、`show` 讀取第一位。
- `control`（字串，選填）：供 `set`：按鈕或搖桿軸，或以 `+` 連接之多數：`b`, `y`, `select`, `start`, `up`, `down`, `left`, `right`, `a`, `x`, `l`, `r`, `l2`, `r2`, `l3`, `r3`, `left_x`, `left_y`, `right_x`, `right_y`。
- `value`（整數，選填）：供 `set`：1 按住按鈕，0 放開；軸為 -32768 至 32767。

### OPTION

顯示 RetroArch 選項——暫停、快轉、音量、幀數、存檔格等——或開關其一、設定音量。

- `action`（`show`/`set`，必填）：`show` 顯示單一選項或全部；`set` 設定其一。
- `option`（字串，選填）：選項名稱，如 `show` 所列出。
- `state`（`on`/`off`，選填）：供 `set`。
- `value`（數值，選填）：供設定音量，取代 `state`：分貝，-80 至 12。

### CORE_OPTION

顯示執行中核心的選項——key、value 與說明——或將其設為其中一個值。

- `action`（`show`/`set`，必填）：`show` 顯示核心選項，或連同其可取值顯示單一選項；`set` 設定其一。
- `option`（字串，選填）：key，如 `show` 所列出。
- `value`（字串，選填）：供 `set`：`show` 為該 key 列出的值之一。

### QUIT

離開 RetroArch。無參數。

### REINIT

重新啟動影片或音效驅動，或全部驅動。

- `driver`（`video`/`audio`/`all`，必填）。

## 畫面與截圖

### GET_FRAME

取目前螢幕上的內容畫面，以縮放至 `size` 的圖片回傳；不寫入檔案。適用於記憶體無法回答的場合——RAM 未映射的遊戲，或想實際查看時。

- `size`（整數，選填）：最長邊上限，64 至 640；留空時為 320。

實測回應（2026-12-22，留空 `size`）：`content` 含兩個區塊——`image` 區塊（`mimeType=image/png`，base64 編碼的目前畫面）與 `text` 區塊（形如 `GET_FRAME 256x224`，即畫面尺寸）。與 `SCREENSHOT` 不同，**無檔案路徑區塊**，呼應其「不寫入檔案」的設計。

### SCREENSHOT

截圖。無參數。

實測回應（2026-12-22）：`content` 含兩個區塊——`image` 區塊（`mimeType=image/png`，
base64 編碼的 PNG，直接內嵌於回應）與 `text` 區塊（寫入磁碟的截圖檔案路徑，形如
`<RetroArch 安裝目錄>/screenshots/<內容名>-<時間戳>.png`）。即 `SCREENSHOT`
**同時內嵌回傳圖片並寫入 PNG 檔案**；對比的 `GET_FRAME` 僅內嵌回傳、不寫入檔案。

### SET_SHADER

載入指定路徑的 shader preset。

- `preset`（字串，必填）：shader preset 路徑，絕對路徑或位於 shader 目錄下；空字串關閉 shader。

### SHOW_MSG

在螢幕上顯示訊息。

- `message`（字串，必填）：訊息文字。

## 記憶體與 WATCH

### READ_CORE_MEMORY

自系統位址讀取核心記憶體位元組。回傳位址與位元組（十六進位）；每個請求的範圍各佔一行。

- `address`（字串，必填）：要讀取的位址，十六進位。
- `bytes`（整數，必填）：位元組數。
- `more`（字串，選填）：同一請求中的更多範圍，以位址與位元組數配對表示：`"4a2 18 568 18"`。每個範圍各回傳一行，以範圍表示。

### WRITE_CORE_MEMORY

將位元組寫入系統位址的核心記憶體。回傳位址與寫入的位元組數。

- `address`（字串，必填）：要寫入的位址，十六進位。
- `bytes`（字串，必填）：要寫入的位元組，十六進位，以空格區隔。

### GET_MEMORY_MAP

核心記憶體映射：`start`、`length`、`select` 與 `disconnect`，十六進位，如 `READ_CORE_MEMORY` 所需。核心若無映射，則列出其交出的 RAM：`space core`：系統 RAM 自 0 起，save RAM 在其後。無參數。

### WATCH

以標籤監控位元組：每次 step 的回應都附有監控值，故事後無須讀取。未給定 watches 時，回傳每個值（十進位）。內容關閉時清除。

- `watches`（字串，選填）：標籤與十六進位位址配對，如 `GET_MEMORY_MAP` 所提供：`"x 86 mode 770"`；`"x 6d:86"` 將兩讀為一個值。再次監控同標籤即取代之；位址停止時為 off。最多 16 個，扣除 off 後計數。

## 選單與磁片

### MENU

RetroArch 自身選單，非遊戲選單。回傳操作後所顯示的內容：標題、一頁項目、目前的選取。Ozone：左移達分頁，上下選擇，右返回。XMB：左右切換分頁。

- `action`（`show`/`open`/`close`/`select`/`up`/`down`/`left`/`right`/`a`/`b`/`type`，必填）：`select` 移動至 `index`；左右改變數值，`a` 確認，`b` 返回，`type` 回應鍵盤輸入。
- `text`（字串，選填）：供 `type`：輸入並確認的文字。
- `index`（整數，選填）：一個項目：`select`、`left`、`right` 與 `a` 對其作用。
- `from`（整數，選填）：列出的第一個項目；否則為含目前選取的頁面。

### DISK

退出或載入虛擬磁片，或選擇下／上一個磁片映像。

- `action`（`eject`/`next`/`prev`，必填）：`eject` 退出或載入。

## 記錄與清單

### GET_LOG

取得 RetroArch 自指定行以來的日誌，含下次查詢起點（`next`）與已缺失的行數（`skipped`）。

- `since`（整數，選填）：要取的第一行，如 `next` 所提供；留空時為 0。

### LIST_PLAYLISTS

列出播放清單（`GET_PLAYLIST` 所需的形式）；播放歷史與我的最愛為最後兩項。無參數。

### GET_PLAYLIST

播放清單項目，每次 200 筆：索引、標籤、內容與核心路徑，另有下一頁時附 `next`。`search` 僅回傳標籤含有該文字者。

- `playlist`（字串，必填）：播放清單名稱，如 `LIST_PLAYLISTS` 所提供，含 `.lpl` 副檔名。
- `first`（整數，選填）：起始項目；留空時為第一項。
- `search`（字串，選填）：僅回傳標籤含有此文字（不分大小寫）的項目：如 `"mario"` 可直接找到遊戲，無須讀取前置頁面。