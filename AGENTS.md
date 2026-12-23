# 術語 (Terminology)

- **CORE（libretro core）**：由 `LOAD_CONTENT`／`CORE start` 載入的執行核心，**載入遊戲時會一併載入**；`CORE load` 與錯誤訊息 `CORE_OPTION ERROR no core is running: LOAD_CONTENT or CORE start starts one` 中的 core 皆指它。**不是**一般語意的「核心／core」，也與 `mcp_server_enable` 等啟動期設定無關。
- **core option**：執行中 core 自帶的選項，以 `CORE_OPTION show`／`CORE_OPTION set` 讀寫，鍵帶 core prefix（如 `snes9x_region`）；只有 core 在跑時才讀得到。
- **core prefix**：同一 core 所有 option key 共享的命名空間前綴（最長共同前綴切回 `_` 邊界，如 `snes9x_`、`mgba_`）；`tests/cache/core_options.json` 以此作上級分組，切換 core 是新增分組而非覆蓋。
- **前端選項 (frontend option)**：`OPTION show`／`OPTION set` 讀寫的 RetroArch 自身開關（`pause`、`mute`、`volume`…），布林值形如 `on`/`off`。
- **設定鍵 (config key)**：`GET_CONFIG_PARAM` 讀取的 retroarch.cfg 鍵；不支援的鍵回 `unsupported`（拒絕而非值），空值鍵的回應缺少尾隨空白、由 client 解析器抛出 `ValueError`。
- **NCI (Network Control Interface)**：RetroArch 的 UDP 文字指令協定（預設 `127.0.0.1:55355`），本專案以 `RetroArchClient.query()` 送出、回 `<NAME> ...`／`<NAME> ERROR <reason>` 行；指令的手工整理面見 `tests/cache/retroarch_nci_commands.json`。
- **retropad（Network RetroPad）**：fire-and-forget UDP 遙控協定（按鍵與類比輸入），**沒有查詢通道**，定義即 `src/mcp_retroarch/client/retropad.py` 的模組常數（快取 `tests/cache/retropad_definitions.json`）；由 `RetropadClient` 以 base port 55400 送出。
- **原生 MCP (native/built-in MCP)**：RetroArch **內建**的 MCP 伺服器（nightly，`network/mcp_server.c`），HTTP `127.0.0.1:55357/mcp` + bearer token（`RETROARCH_MCP_TOKEN`）；client 為 `native_mcp.py`，文件 `docs/mcp-server.md`（快取於 `tests/cache/docs/mcp-server.md`）。與 NCI 是同一份 RetroArch 狀態的兩個窗口。
- **專案 MCP (project MCP / mcp-retroarch)**：**本專案**對外提供的 MCP 伺服器（`python -m mcp_retroarch`，stdio transport），`register_tools` 將其 tool 轉譯到各後端 client：NCI（`RetroArchClient`）、原生 MCP（`NativeMCPClient`）、retropad（`RetropadClient`）。供 AI caller 連線的是它，不是原生 MCP。

# 文件撰寫原則 (Documentation Principles)

- **不寫非必要內容**——文件（含本檔）不得承載可由產物、列舉或程式碼自行推得的量化事實（計數、總數、「幾個範圍／幾支腳本」等）：此類數字隨內容更新即失效，迫使文件跟著改動。僅在確實需要（協定固定值、契約上限等）時才寫，並與來源保持一致。

# 邏輯設計原則 (Logic Design Principles)

- **可共用邏輯應抽離而非寫死 (Extract Shared Logic, Don't Hardcode)**——本質上可共用的邏輯，必須抽離為獨立、可複用的單元，禁止寫死於某特定邏輯之下。
- **不因單一使用者判定為非共用 (No Single-Caller Assumption)**——不得以「目前只有一個使用端」為由認定邏輯非共用而將其寫死；共用性依邏輯本質判定，與當前呼叫端數量無關。
- **RetroArch 底層指令邏輯優先共用 (Shared Low-Level Command Logic)**——RetroArch 的底層指令相關邏輯應優先設計為可共用邏輯，並預留可被 NCI、原生 MCP 與專案 MCP 三方使用的機制，不得綁定於任一窗口。

# 執行器腳本 (Runner Scripts)

## run-tests-by-auto.bat

命令固定為 `pytest`，`%*` 轉接 pytest 參數：

```sh
./run-tests-by-auto.bat                          # 跑完整測試套件（pyproject 設定 testpaths = tests）
./run-tests-by-auto.bat tests/test_retroarch.py   # 只跑單一測試檔
./run-tests-by-auto.bat -k retropad -v            # 其他 pytest 參數皆可轉接
```

## run-by-auto.bat

通用執行器，`%*` 即想要執行的任何命令或腳本：

```sh
./run-by-auto.bat tests/scripts/dump_native_mcp_tools.py   # 執行 dump 腳本（需 .env 提供 RETROARCH_MCP_TOKEN）
./run-by-auto.bat <其他命令>
```

# 測試執行規則 (Test Execution Rules)

- **僅在變更涉及既有測試所涵蓋的邏輯時才執行測試**——純文件、註解或與測試無關的變更一律不跑測試。
- **禁止虛假測試 (Fake Testing)**——不得為「形式上有驗證」而執行與變更無關的測試，或在未實際執行的情況下聲稱測試通過。
- **報告真實性 (Truthful Reporting)**——只報告實際執行且有真實結果的驗證；未執行測試時須明確說明未執行及其具體原因，不得以模糊措辭掩蓋。

# 環境與設定查詢限制 (Environment & Settings Query Restrictions)

- **禁止未經授權查詢環境變數 (Environment Variables)**——不得讀取、列出或探測 `process.env`、shell 環境變數或 `.env` 內容；僅當任務明確依賴特定變數且已獲使用者授權時，才可最小範圍讀取。
- **禁止未經授權查詢 OpenCode 設定 (OpenCode Settings)**——不得讀取 OpenCode 的設定檔、config、session 儲存或內部狀態；遭遇相關疑問時應直接向使用者請示，不得自行探索。

# tests/cache 定義快取

`tests/cache/` 存放 client 定義快取，產生腳本位於 `tests/scripts/`。各份的定義來源性質不同：

| 快取檔 | 內容 | 來源性質 |
| :--- | :--- | :--- |
| `native_mcp_tools.json` | RetroArch 內建 MCP 伺服器的 tool 定義（含 `inputSchema`／`outputSchema`） | **即時抓取**：向 `http://127.0.0.1:55357/mcp` 發出 `tools/list` 請求；伺服器自身的表面為唯一來源 |
| `retropad_definitions.json` | Network RetroPad 的靜態定義：`BUTTON_IDS`（按鍵 ID）、`ANALOG_INDEX`、裝置 ID | **模組反射**：協定為 fire-and-forget UDP、沒有查詢通道，定義即 `src/mcp_retroarch/client/retropad.py` 的模組常數 |
| `retroarch_nci_commands.json` | NCI (Network Control Interface) 的文字指令（wire 參數與回應形狀） | **人工整理**：NCI 沒有列舉端點，指令表面整理自 `src/mcp_retroarch/client/retroarch.py` 的方法 |

`OPTION` 清單鍵、`GET_CONFIG_PARAM` 可讀鍵與 `CORE_OPTION` 清單鍵分屬不同範圍，交集很小；比較結果記錄於 `tests/cache/option_vs_config_params.json`。

> [!IMPORTANT]
> **查詢 RetroArch 內建 MCP server 的 tool 概要時，可先查 `tests/cache/native_mcp_tools.json`**（含完整 `inputSchema`／`outputSchema`），不必向 `127.0.0.1:55357` 發 `tools/list` 連線；僅當快取過期或需確認即時表面時才重新執行 `dump_native_mcp_tools.py`。

## 如何更新

各支腳本皆透過專案根目錄的 `run-by-auto.bat` 執行（自動載入 `.env` 的環境變數）：

```sh
./run-by-auto.bat tests/scripts/dump_native_mcp_tools.py     # 需 RetroArch 在線
./run-by-auto.bat tests/scripts/dump_retropad_definitions.py # 靜態輸出，無需連線
./run-by-auto.bat tests/scripts/dump_retroarch_commands.py    # 靜態輸出，無需連線
```

`dump_native_mcp_tools.py` 需 RetroArch (nightly) 在線且啟用內建 MCP 伺服器（`mcp_server_enable = true`），bearer token 由 `.env` 的 `RETROARCH_MCP_TOKEN` 提供；host／port 可用 `RETROARCH_NATIVE_MCP_HOST`／`RETROARCH_NATIVE_MCP_PORT` 覆寫。
