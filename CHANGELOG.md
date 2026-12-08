# 更新紀錄（CHANGELOG）

## [v2.0.0] - 2026-12-08
### 新增功能
- **淨新 Token 與等效成本節省**：新增 `netNewTokens`（新輸入 + 輸出）指標，並依模型費率估算等效 API 成本與快取節省比例。
- **來源環境與子代理拆解**：區分 `桌面主程式`、`agy CLI`、`Antigravity IDE` 及 `主對話 vs 子代理（Subagent）`，並支援上方來源篩選器。
- **最大上下文峰值（Peak Context）與 `/compact` 提示**：統計單輪最高上下文長度與單輪平均消耗，超過 `150K` 自動標示警示。
- **24 小時趨勢與同期增減比較**：新增「近 24 小時逐時」與「24 時段分佈」圖表模式，並在額度卡片顯示與昨日同時段／上週同期的增減百分比（`Δ%`）。
- **模型友善名稱與代理深度指標**：將模型 ID 轉為可讀名稱（例如 `Gemini 4 Carbon (Medium)`），新增 `thinking` 推理比例與每次提問平均回應輪數／工具呼叫數。
- **對話搜尋與報表匯出**：新增對話關鍵字搜尋、4 種排序模式，以及 `export_usage_report` 工具（匯出 Excel 相容 UTF-8 BOM `.csv` 與完整 `.json`）。
- **跨平台與專案文件化**：完整支援 Linux / macOS / Windows 路徑與 Python 偵測，新增 `install.sh`、`install.ps1`、`install.bat`、`sync-gdrive.sh` 與完整繁中文件。

## [v1.2.0] - 2026-12-08
### 新增功能
- 後端新增帶 300 秒快取的 `get_version_info()`，偵測本機 `agy` CLI 版本與 Antigravity 主程式／Language Server 版本。
- 前端標題列與頁尾顯示 `agy vX.Y.Z` 與 `Antigravity vX.Y.Z` 版本標籤。

## [v1.1.0] - 2026-12-07
### 新增功能
- 支援自訂每日／每週／每月 Token 額度上限與消耗速率預估、重置倒數計時。
- 新增依專案篩選功能與多根目錄（`antigravity` / `antigravity-cli`）彙整。

## [v1.0.0] - 2026-12-07
### 初始版本
- 建立 MCP Apps（SEP-1865）用量儀表板外掛，提供 KPI 總覽、每日堆疊長條圖、模型與工具分佈及對話用量排行。
