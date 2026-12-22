# tests/cache 定義快取

`tests/cache/` 存放三份 client 定義快取，產生腳本位於 `tests/scripts/`。三者的定義來源性質不同：

| 快取檔 | 內容 | 來源性質 |
| :--- | :--- | :--- |
| `native_mcp_tools.json` | RetroArch 內建 MCP 伺服器的 30 個 tool 定義（含 `inputSchema`／`outputSchema`） | **即時抓取**：向 `http://127.0.0.1:55357/mcp` 發出 `tools/list` 請求；伺服器自身的表面為唯一來源 |
| `retropad_definitions.json` | Network RetroPad 的靜態定義：`BUTTON_IDS`（16 個按鍵 ID）、`ANALOG_INDEX`、裝置 ID | **模組反射**：協定為 fire-and-forget UDP、沒有查詢通道，定義即 `src/mcp_retroarch/client/retropad.py` 的模組常數 |
| `retroarch_nci_commands.json` | NCI (Network Control Interface) 的 17 個文字指令（wire 參數與回應形狀） | **人工整理**：NCI 沒有列舉端點，指令表面整理自 `src/mcp_retroarch/client/retroarch.py` 的方法 |

> [!IMPORTANT]
> **查詢 RetroArch 內建 MCP server 的 tool 概要時，可先查 `tests/cache/native_mcp_tools.json`**（含完整 `inputSchema`／`outputSchema`），不必向 `127.0.0.1:55357` 發 `tools/list` 連線；僅當快取過期或需確認即時表面時才重新執行 `dump_native_mcp_tools.py`。

## 如何更新

三支腳本皆透過專案根目錄的 `run-by-auto.bat` 執行（自動載入 `.env` 的環境變數）：

```sh
./run-by-auto.bat tests/scripts/dump_native_mcp_tools.py     # 需 RetroArch 在線
./run-by-auto.bat tests/scripts/dump_retropad_definitions.py # 靜態輸出，無需連線
./run-by-auto.bat tests/scripts/dump_retroarch_commands.py    # 靜態輸出，無需連線
```

`dump_native_mcp_tools.py` 需 RetroArch (nightly) 在線且啟用內建 MCP 伺服器（`mcp_server_enable = true`），bearer token 由 `.env` 的 `RETROARCH_MCP_TOKEN` 提供；host／port 可用 `RETROARCH_NATIVE_MCP_HOST`／`RETROARCH_NATIVE_MCP_PORT` 覆寫。另兩支腳本為純靜態輸出，不產生任何連線。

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
