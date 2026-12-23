# NCI OPTION 查詢與設定鍵可用性 (OPTION Queries & Config Key Availability)

以 `src/mcp_retroarch/client/retroarch.py` 的 `RetroArchClient.query()`（NCI UDP 55355）實測 OPTION 家族指令的回傳，並確認五個 `retroarch.cfg` 設定鍵在 NCI 兩個查詢介面中的可用性。實測對象為 RetroArch 1.22.2。

## 指令文件格式

依据 libretro/RetroArch `docs/mcp-server.md`（Options 章節）：

- `OPTION show [option]` — 無參數時列出全部選項（tab 分隔的 `name<TAB>value`，每行一個）；带名稱時只回該選項。
- `OPTION set <option> on|off` — 設定狀態；已經是目標狀態時同樣成功（冪等）。
- `GET_OPTION <name>` 與 `OPTION show <name>` 為同一查詢的兩種形式（`GET_OPTION pause` = `OPTION show pause`）。
- 文件明言 `GET_CONFIG_PARAM` 的工作由 `OPTION` 涵蓋，但實測顯示兩者範圍不同（見下）。

## 實測結果

### 無參數形式

```text
query('GET_OPTION')   → 完整選項清單（同 OPTION show）
query('OPTION')        → OPTION ERROR one of show|set
query('OPTION show')   → 完整選項清單（同 GET_OPTION）
```

`OPTION` 無參數的回傳與文件一致：line 介面以 `ERROR one of show|set` 列出不存在動作的合法選項。

### 加上參數（五個設定鍵 × 兩種形式）

十個查詢全部回傳相同錯誤：

```text
GET_OPTION <key>   → GET_OPTION ERROR no such option <key>; OPTION show lists them
OPTION show <key>  → OPTION ERROR no such option <key>; OPTION show lists them
```

| 鍵 | `GET_OPTION` | `OPTION show` |
|---|---|---|
| `mcp_server_enable` | `no such option` | `no such option` |
| `network_cmd_enable` | `no such option` | `no such option` |
| `network_remote_enable` | `no such option` | `no such option` |
| `pause_nonactive` | `no such option` | `no such option` |
| `pause_on_disconnect` | `no such option` | `no such option` |

### 對照組：OPTION 清單內的鍵可讀（`system_directory`）

同一份查詢腳本改測 `OPTION show` 實際清單中存在的鍵，兩種形式均成功且結果一致：

```text
GET_OPTION system_directory   → system_directory	D:\Program Files (Game)\Emulator\RetroArch-Win64\system
OPTION show system_directory  → system_directory	D:\Program Files (Game)\Emulator\RetroArch-Win64\system
```

`system_directory` 屬於 `OPTION show` 清單中的目錄路徑類選項，因此 OPTION 查詢可讀；五個啟動期 cfg 鍵不在清單內，故兩個介面都讀不到。這印證了「OPTIONS 查詢的可用性取決於該鍵是否在 `OPTION show` 的清單中」——與 build 的編譯選項有關。

## 結論：這五個鍵在 NCI 不可讀

1. **`GET_CONFIG_PARAM` 白名單**：五個鍵全部回 `unsupported`（實測見 `docs/mcp-retroarch/connectivity-introspection-tools.md` 的 `retroarch_get_config` 一節）。
2. **`OPTION` 選項系統**：`OPTION show` 的實際清單（35 項）只含**執行期狀態**（pause、fast_forward、slow_motion、mute、volume、shader、rewind、chevos 等）與**目錄路徑**（savefile_directory、savestate_directory、log_dir、cache_directory、system_directory 等），不含這五個鍵。
3. 因此這五個鍵是 `retroarch.cfg` 的啟動期設定，**既不在 NCI 的可讀白名單，也不在 OPTION 的選項清單**——只能透過 RetroArch GUI（Settings → Network 等）或手動編輯 `retroarch.cfg` 確認。
4. 文件亦明言 "Which options a build has depends on what it was built with"——若未來 build 將這些鍵納入選項系統，`OPTION show` 的清單就會出現對應項目；屆時本文件的結論需同步更新。

## 實測腳本

查詢腳本與完整輸出位於系統臨時目錄（非專案產物）：

- `T:\opencode\probe_nci_options.py` — 透過 `RetroArchClient.query()` 送出指令並列出原始回覆
- `T:\opencode\option_replies.txt` — 十個查詢的原始輸出
