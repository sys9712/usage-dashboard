# Antigravity 用量儀表板 — 設計決策與對話架構紀錄

- **建立日期**：2026-12-08
- **來源對話 ID**：`144307ec-6c41-4279-8c6c-54eb9f5d26eb`
- **適用版本**：`usage-dashboard v1.2.0` → `v2.0.0`
- **本機專案暨外掛路徑**：`~/.gemini/config/plugins/usage-dashboard`
- **Google Drive 專案資料夾**：`AI專案 / 用量儀表板`（Folder ID: `1oEO4wZpDvjNO2VM8R5nN4T2367omNvva`）

---

## 1. 背景與核心訴求

1. 在儀表板介面加入本機 **`agy` CLI** 與 **Antigravity 主程式** 版本資訊，讓使用者一眼掌握執行環境。
2. 全面強化用量資訊的可讀性與實用度，解決「只看總 Token 容易受快取重用膨脹干擾」的問題。
3. 將所有原始碼、跨平台安裝腳本與技術文件集中整理至「用量儀表板」專案並同步到 Google Drive，方便在 Linux、macOS 與 Windows 多台電腦安裝使用並追蹤後續每一次變更。

---

## 2. `v1.2.0` 版本偵測設計與踩坑紀錄

### 2.1 `agy` CLI 版本偵測
- **決策**：實作 `_detect_agy_cli()`，透過 `shutil.which("agy")` 與跨平台標準路徑依序尋找執行檔，並以 `subprocess.run([cand, "--version"], stdin=subprocess.DEVNULL, timeout=2.5)` 擷取語意化版本號（例如 `1.5.16`）。
- **快取機制**：引入 `300` 秒記憶體快取（`_VERSION_CACHE`），避免每次前端切換篩選條件時重複啟動子行程。

### 2.2 Antigravity 主程式版本偵測（重要踩坑）
- **踩坑發現**：直接對 `language_server`（或主程式二進位檔）帶入 `--version` 旗標**不會印出版本後結束**，而是會啟動完整的 Language Server 常駐行程並卡住等待輸入。
- **最終解法**：`_detect_app_version()` 絕對不執行 `language_server` 或 `antigravity` 二進位檔，改為直接以 Python 解析靜態封裝檔 `app.asar` 的前 16-byte 二進位標頭與 JSON 索引，直接讀取內嵌 `package.json` 的 `version` 欄位（例如 `2.35.0`），並以環境變數 `ANTIGRAVITY_LS_VERSION`（例如 `hub-2.35.0`）作為備援。

---

## 3. `v2.0.0` 六大進階指標與架構決策

| 功能項目 | 資料來源與判定依據 | 實作設計與計算公式 |
| :--- | :--- | :--- |
| **① 淨新 Token 與等效成本估算** | `transcript.jsonl` 的 `input_tokens`、`cache_read_tokens`、`output_tokens`、`model` | 定義 `netNew = input + output` 作為實際新增消耗；費率估算 `estimate_turn_cost()` 採 `Flash/Lite`（新輸入 `$0.30/1M`、快取 `$0.03/1M`、輸出 `$2.50/1M`）與旗艦模型（新輸入 `$1.25/1M`、快取 `$0.125/1M`、輸出 `$10.00/1M`），算出等效成本與快取節省比例。 |
| **② 來源環境與子代理拆解** | `~/.gemini/antigravity*` 目錄名、`project_id`、`conversation_summaries`（`source`、`agent_name`、`parent_conversation_id`、`nesting_depth`）及 `conversation_parents` 表 | 區分 `envSource`（`app` 桌面主程式 / `cli` agy CLI / `ide` Antigravity IDE）與 `actorType`（`main` 主對話 / `subagent` 子代理），並統計對話內 `invoke_subagent` 呼叫次數，支援頂部獨立篩選。 |
| **③ Peak Context 與 `/compact` 警示** | 逐輪累加計算 `turn_ctx = input_tokens + cache_read_tokens` | 取單一對話最高單輪 `peakContext` 與全域峰值；超過 `150,000` tokens 標記 `compactRecommended = true`（`>= 220K` 顯示紅色警示），提醒使用 `/compact` 壓縮上下文。 |
| **④ 24 小時趨勢與同期增減比較** | `created_at` 轉本地時區時間戳 | 圖表支援 **每日趨勢**、**近 24 小時連續時段（`byHourRecent24`）**、**24 小時尖峰分佈（`byHourClock`）**；點選「今天」自動切至近 24 小時。額度卡片計算今日 vs 昨日同時段（或全天）及本週 vs 上週同期之 `Δ%`。 |
| **⑤ 模型友善名稱與代理深度** | `model` ID、`thinking` 欄位、`USER_INPUT` 與 `tool_calls` 數量 | `format_model_display_name()` 自動轉譯推理強度後綴（如 `gemini-4-carbon-medium` → `Gemini 4 Carbon (Medium)`）；統計含 `thinking` 推理的回合佔比、`turnsPerUserMessage` 與 `toolsPerUserMessage`。 |
| **⑥ 對話搜尋與報表匯出** | App-only MCP 工具 `export_usage_report` | `get_usage_data` 上限提升至 250 筆（`open_usage_dashboard` 維持 100 筆以確保 Trajectory payload 遠低於 1 MiB 限制）；匯出至 `~/Downloads` 或 `~/下載`，CSV 使用 `utf-8-sig`（UTF-8 BOM）確保 Windows / macOS Excel 開啟不亂碼，並支援在支援側邊欄的視圖中透過 `com.google.antigravity/toggle-aux-pane` 直接預覽。 |

---

## 4. 跨平台相容與多電腦同步架構

1. **為什麼保留本機 `~/.gemini/config/plugins/usage-dashboard/`？**
   - Antigravity 執行期必須從使用者設定目錄 `~/.gemini/config/plugins/<name>/` 探索並載入外掛（`plugin.json` + `mcp_config.json`）。因此保留此目錄作為「啟用中外掛 + Git 本地版本庫」，並搭配 `README.md`、`DEVELOPMENT.md`、`USER_MANUAL.md`、`CHANGELOG.md` 與跨平台安裝腳本同步至 Google Drive。
2. **Windows / macOS / Linux 關鍵相容處理**：
   - **SQLite 唯讀連線**：改用 `db_path.resolve().as_uri() + "?mode=ro"`，避免 Windows `C:\...` 路徑在 SQLite `file:` URI 解析失敗。
   - **路徑正規化**：`resolve_project_info()` 處理 `file:///C:/...` 前導斜線與反斜線，正確解析專案名稱。
   - **安裝腳本**：提供 `install.sh`（Linux / macOS）與 `install.ps1` + `install.bat`（Windows，自動避開 Microsoft Store 空殼 `python` 捷徑，改寫目標機的 `mcp_config.json` 並保留既有的 `data/settings.json`）。
3. **Google Drive 上傳實務注意**：
   - 使用 `gdrive` CLI 連續大量呼叫 API 時可能觸發共享 OAuth 專案每分鐘速率限制（`403 rateLimitExceeded`），同步腳本 `sync-gdrive.sh` 已內建間隔等待與重試機制。

---

## 5. 後續在「用量儀表板」專案內延續開發的指引

由於 Antigravity 已建立的對話屬於不可變的 `projectId`（無法事後從全域對話改掛專案），建議採用以下工作流程：

1. 在 Antigravity 左側邊欄 **「專案（Projects）」** 點擊 **`+`**，將本機資料夾 `/home/su/.gemini/config/plugins/usage-dashboard` 綁定為「**用量儀表板**」專案。
2. 之後在該專案下開啟新對話時，所有新對話都會自動歸類於 `usage-dashboard` 專案底下統計；需要延續此對話脈絡時，只要在輸入框以 **`@`** 引用本文件 [DESIGN_LOG.md](./DESIGN_LOG.md) 或舊對話即可無縫接軌。
3. 每次修改完成後，依序執行：
   - 更新 `CHANGELOG.md`
   - `git add -A && git commit -m "..."`
   - 執行 `./sync-gdrive.sh`（或請 AI 同步更新）至 Google Drive `AI專案 / 用量儀表板`。
