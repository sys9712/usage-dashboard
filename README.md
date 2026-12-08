# Antigravity 用量儀表板（`usage-dashboard`）

> 零外部套件依賴、跨平台（Linux / macOS / Windows）的本機 Antigravity Token、專案、額度與工作流分析儀表板（MCP Apps / SEP-1865）。

---

## 核心特色（v2.0.0）

- **環境版本一覽**：自動偵測本機 `agy` CLI（例如 `v1.5.16`）、Antigravity 主程式（`v2.35.0`）、Language Server 與儀表板外掛版本，直接顯示於標題列與頁尾。
- **淨新 Token 與快取節省成本**：區分「實際新送出與產生的淨新 Token（新輸入 + 輸出）」與「快取重用總量」，並依模型類型估算等效 API 成本與快取節省比例。
- **來源環境與子代理佔比**：自動區分 **桌面主程式**、**`agy` CLI**、**Antigravity IDE**，以及 **主對話 vs 子代理（Subagent）** 的消耗與呼叫次數。
- **最大上下文峰值（Peak Context）警告**：追蹤每個對話在單輪達到的最高 Context 長度，超過 `150K` 自動標示「建議 `/compact`」，協助避免長對話持續重複消耗大量快取／輸入 Token。
- **24 小時趨勢與同期增減比較**：
  - 支援 **每日趨勢**、**近 24 小時逐時**、**24 小時尖峰時段分佈** 三種長條圖切換。
  - 今日／本週額度卡片自動計算與「昨日同時段／昨日全天」及「上週同期」的增減百分比（`▲ +X%` / `▼ -X%`）。
- **深度思考與代理執行深度**：自動轉譯模型友善名稱（例如 `Gemini 4 Carbon (Medium)`），並統計含 `thinking` 推理的回合佔比，以及每次提問平均觸發的回應輪數與工具呼叫數。
- **搜尋、多維排序與報表匯出**：對話排行支援即時關鍵字搜尋、4 種排序方式，以及一鍵匯出含 UTF-8 BOM 的 Excel 相容 `.csv` 與完整 `.json` 報表。

---

## 支援平台與跨電腦安裝

本專案純以 Python 3 標準函式庫與單頁 HTML/SVG/JS 構成，**無須 `npm` 或任何第三方套件**，可直接安裝於 Linux、macOS 與 Windows。

### 從 Google Drive 下載後一鍵安裝

1. 從 Google Drive「**AI專案 / 用量儀表板**」下載最新的 `usage-dashboard-v2.0.0.zip` 並解壓縮（或同步整個 `usage-dashboard` 資料夾）。
2. 依作業系統執行對應安裝腳本：
   - **Linux / macOS**：
     ```bash
     cd usage-dashboard
     chmod +x install.sh
     ./install.sh
     ```
   - **Windows 10 / 11**：
     - 直接雙擊 `install.bat`，或於 PowerShell 執行：
       ```powershell
       powershell -ExecutionPolicy Bypass -File .\install.ps1
       ```
3. 安裝腳本會將外掛複製至 `~/.gemini/config/plugins/usage-dashboard/`（Windows 為 `%USERPROFILE%\.gemini\config\plugins\usage-dashboard\`），自動偵測該台電腦的 Python 3 指令寫入 `mcp_config.json`，並保留既有 `data/settings.json` 額度設定。
4. 開啟 Antigravity（或重新載入「MCP 伺服器（MCP Servers）」），即可在左側邊欄或對話中輸入「開啟用量儀表板」使用。

---

## 目錄結構

```text
usage-dashboard/
├── plugin.json             # Antigravity 外掛定義與版本資訊
├── mcp_config.json         # MCP 伺服器啟動設定（支援跨平台 ${PLUGIN_ROOT} / ${PLUGIN_DATA}）
├── bin/
│   └── usage-server.py     # Python MCP Apps (SEP-1865) 後端與本地紀錄彙整核心
├── ui/
│   └── app.html            # 單頁自包含互動式儀表板介面（亮/暗主題自適應）
├── assets/
│   └── logo.svg            # 外掛圖示
├── install.sh              # Linux / macOS 一鍵安裝與更新腳本
├── install.ps1             # Windows PowerShell 安裝與環境偵測腳本
├── install.bat             # Windows 雙擊啟動包裝檔
├── sync-gdrive.sh          # 同步專案原始碼與壓縮包至 Google Drive「AI專案 / 用量儀表板」
├── README.md               # 本專案說明
├── DEVELOPMENT.md          # 系統架構、資料欄位與開發文件
├── USER_MANUAL.md          # 使用手冊與指標解讀指南
└── CHANGELOG.md            # 版本更新紀錄
```

---

## 相關文件

- **開發文件（系統架構、資料來源、計算公式與擴充方式）**：[DEVELOPMENT.md](./DEVELOPMENT.md)
- **使用手冊（介面導覽、`/compact` 優化建議、匯出與多機同步）**：[USER_MANUAL.md](./USER_MANUAL.md)
- **設計決策與對話架構紀錄**：[DESIGN_LOG.md](./DESIGN_LOG.md)
- **版本更新紀錄**：[CHANGELOG.md](./CHANGELOG.md)
