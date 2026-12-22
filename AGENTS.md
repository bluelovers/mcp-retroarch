# tests/cache 定義快取

`tests/cache/` 存放三份 client 定義快取，產生腳本位於 `tests/scripts/`。三者的定義來源性質不同：

| 快取檔 | 內容 | 來源性質 |
| :--- | :--- | :--- |
| `native_mcp_tools.json` | RetroArch 內建 MCP 伺服器的 30 個 tool 定義（含 `inputSchema`／`outputSchema`） | **即時抓取**：向 `http://127.0.0.1:55357/mcp` 發出 `tools/list` 請求；伺服器自身的表面為唯一來源 |
| `retropad_definitions.json` | Network RetroPad 的靜態定義：`BUTTON_IDS`（16 個按鍵 ID）、`ANALOG_INDEX`、裝置 ID | **模組反射**：協定為 fire-and-forget UDP、沒有查詢通道，定義即 `src/mcp_retroarch/client/retropad.py` 的模組常數 |
| `retroarch_nci_commands.json` | NCI (Network Control Interface) 的 17 個文字指令（wire 參數與回應形狀） | **人工整理**：NCI 沒有列舉端點，指令表面整理自 `src/mcp_retroarch/client/retroarch.py` 的方法 |

## 如何更新

三支腳本皆透過專案根目錄的 `run-by-auto.bat` 執行（自動載入 `.env` 的環境變數）：

```sh
./run-by-auto.bat tests/scripts/dump_native_mcp_tools.py     # 需 RetroArch 在線
./run-by-auto.bat tests/scripts/dump_retropad_definitions.py # 靜態輸出，無需連線
./run-by-auto.bat tests/scripts/dump_retroarch_commands.py    # 靜態輸出，無需連線
```

`dump_native_mcp_tools.py` 需 RetroArch (nightly) 在線且啟用內建 MCP 伺服器（`mcp_server_enable = true`），bearer token 由 `.env` 的 `RETROARCH_MCP_TOKEN` 提供；host／port 可用 `RETROARCH_NATIVE_MCP_HOST`／`RETROARCH_NATIVE_MCP_PORT` 覆寫。另兩支腳本為純靜態輸出，不產生任何連線。