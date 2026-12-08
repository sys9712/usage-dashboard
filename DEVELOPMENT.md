# Antigravity 用量儀表板 — 開發文件

## 1. 系統架構總覽

本外掛實作 **MCP Apps（SEP-1865）** 規格，採用 **「零依賴 Python 標準函式庫後端 + 單檔自包含 HTML/SVG/JS 前端」** 設計，並透過 Antigravity 外掛機制在對話內（Inline）、側邊欄（`aux_pane`）與左側主選單（`global`）三種介面中運行。

```mermaid
flowchart TB
    subgraph Host["Antigravity 主程式 / IDE / CLI"]
        UIFrame["隔離 Iframe (SEP-1865 postMessage)"]
        MCPHost["MCP Host (stdio JSON-RPC)"]
    end

    subgraph Plugin["usage-dashboard 外掛"]
        HTML["ui/app.html (單頁介面 & SVG 圖表)"]
        Server["bin/usage-server.py (MCP Server)"]
        Settings["${PLUGIN_DATA}/settings.json"]
    end

    subgraph LocalData["本機資料來源 (~/.gemini/antigravity*/)"]
        DB["conversation_summaries.db (SQLite 只讀)"]
        Logs["brain/<id>/.system_generated/logs/transcript*.jsonl"]
        Bin["agy CLI & 靜態 app.asar"]
    end

    UIFrame <-->|JSON-RPC postMessage| HTML
    HTML -->|tools/call: get_usage_data / save / export| MCPHost
    MCPHost <-->|stdio| Server
    Server -->|read| DB
    Server -->|parse| Logs
    Server -->|version| Bin
    Server <-->|read/write| Settings
```

---

## 2. MCP 工具清單與介面設計

| 工具名稱 | 可見性（Visibility） | 用途 |
| :--- | :--- | :--- |
| `open_usage_dashboard` | Model + App | 主入口工具，綁定 `ui://usage-dashboard/app.html` 與 `global` / `aux_pane` 入口；為確保 Trajectory 輕量，對話列表上限為 100 筆。 |
| `get_usage_data` | App Only | 供前端篩選區間、來源、專案、模型與手動重新整理時呼叫；對話列表上限為 250 筆。 |
| `save_usage_settings` | App Only | 將每日／每週／每月 Token 額度上限寫入 `${PLUGIN_DATA}/settings.json`。 |
| `export_usage_report` | App Only | 匯出目前篩選與搜尋後的全部對話明細與彙總數據至本機 `Downloads`／`下載` 目錄（CSV 採 UTF-8 BOM `utf-8-sig`，JSON 含完整結構）。 |

---

## 3. 資料來源與計算規格

### 3.1 多來源自動掃描
`get_gemini_roots()` 會掃描 `~/.gemini/` 下所有 `antigravity*` 目錄（包含 `antigravity`、`antigravity-cli`、`antigravity-ide`），並支援環境變數 `ANTIGRAVITY_BRAIN_DIR` 覆寫。

### 3.2 來源環境與子代理判定
- **來源環境（`envSource`）**：依目錄名稱、`project_id` 與 `conversation_summaries.source` 區分為 `app`（桌面主程式）、`cli`（`agy CLI`）或 `ide`（`Antigravity IDE`）。
- **對話角色（`actorType`）**：檢查 `conversation_summaries` 中的 `parent_conversation_id`、`nesting_depth`、`agent_name` 及 `conversation_parents` 表；若存在父對話或代理名稱則標記為 `subagent`（子代理），否則為 `main`（主對話）。

### 3.3 淨新 Token 與等效 API 成本估算
- `netNew = input_tokens + output_tokens`
- `total = input_tokens + cache_read_tokens + output_tokens`
- `cacheHitRate = cache_read_tokens / (input_tokens + cache_read_tokens) * 100`
- **估算費率（`estimate_turn_cost`）**：
  - `flash` / `lite` 系列：新輸入 `$0.30 / 1M`、快取讀取 `$0.03 / 1M`、輸出 `$2.50 / 1M`。
  - 其他旗艦／推理模型：新輸入 `$1.25 / 1M`、快取讀取 `$0.125 / 1M`、輸出 `$10.00 / 1M`。
  - 同時計算未啟用快取時的等效費用 `uncachedEquivalentCostUsd`，差額即為 `estimatedSavedUsd`。

### 3.4 Peak Context 與時間窗
- **Peak Context**：單一對話所有回應中 `max(input_tokens + cache_read_tokens)`；超過 `150,000` tokens 標記為 `compactRecommended = true`。
- **同期比較**：計算「今日 vs 昨日同時段（或昨日全天）」與「本週一至今 vs 上週同星期同時段」，無視上方 `days` 篩選器，但尊重 `project`、`model`、`source` 篩選。
- **24 小時趨勢**：
  - `byHourRecent24`：以目前整點往前推 23 小時的連續 24 個小時格。
  - `byHourClock`：依篩選區間累計 `00:00`–`23:00` 各時段總消耗。

---

## 4. 跨平台相容性設計

- **SQLite 只讀連線**：一律以 `db_path.resolve().as_uri() + "?mode=ro"` 連線，解決 Windows 磁碟機路徑（`C:\...`）在 `file:` URI 格式下的相容問題。
- **Windows 路徑與磁碟機代號**：`resolve_project_info()` 會正規化 `file:///C:/...` 前導斜線與反斜線，正確擷取工作區資料夾名稱。
- **`agy` CLI 與主程式版本偵測**：
  - Windows 自動偵測 `agy.exe`、`agy.cmd`、`agy.bat` 與 `%LOCALAPPDATA%\Programs\Antigravity`、`WinGet\Links`；macOS 支援 `/opt/homebrew/bin/agy` 與 `/Applications/Antigravity.app`；Linux 支援 `~/.local/bin/agy` 等路徑。
  - 主程式版本直接解析靜態 `app.asar` 的 JSON Header 讀取 `package.json` 中的 `version`（**不啟動主程式或 `language_server` 二進位檔**），並快取 300 秒避免重複執行子行程。

---

## 5. 修改與除錯流程

1. 修改本機 `~/.gemini/config/plugins/usage-dashboard/` 內的檔案。
2. 執行語法檢查與 JSON-RPC 單元測試：
   ```bash
   python3 -m py_compile bin/usage-server.py
   ```
3. 若 Antigravity 正在執行，於「設定（Settings）> MCP 伺服器（MCP Servers）」重啟 `usage-dashboard_usage-dashboard`，或向 Language Server 呼叫 `RefreshMcpServers`。
4. 提交 Git 變更並同步至雲端：
   ```bash
   git add -A && git commit -m "你的修改說明"
   ./sync-gdrive.sh
   ```
