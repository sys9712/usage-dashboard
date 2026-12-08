#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
TARGET_DIR="${HOME}/.gemini/config/plugins/usage-dashboard"

echo "=== Antigravity 用量儀表板 (usage-dashboard) 安裝／更新工具 ==="

PYTHON_CMD=""
for cand in python3 python; do
  if command -v "$cand" >/dev/null 2>&1; then
    if "$cand" -c 'import sys; sys.exit(0 if sys.version_info[0] >= 3 else 1)' >/dev/null 2>&1; then
      PYTHON_CMD="$cand"
      break
    fi
  fi
done

if [ -z "$PYTHON_CMD" ]; then
  echo "錯誤：找不到 Python 3，請先安裝 Python 3.8+ 後再執行。" >&2
  exit 1
fi

echo "偵測到 Python：$($PYTHON_CMD --version) ($PYTHON_CMD)"

mkdir -p "$TARGET_DIR"

if [ "$SCRIPT_DIR" != "$TARGET_DIR" ]; then
  echo "正在複製外掛檔案至：$TARGET_DIR"
  for item in plugin.json mcp_config.json README.md DEVELOPMENT.md USER_MANUAL.md CHANGELOG.md install.sh install.ps1 install.bat sync-gdrive.sh .gitignore; do
    if [ -f "$SCRIPT_DIR/$item" ]; then
      cp -f "$SCRIPT_DIR/$item" "$TARGET_DIR/$item"
    fi
  done
  for dir in assets bin ui; do
    if [ -d "$SCRIPT_DIR/$dir" ]; then
      mkdir -p "$TARGET_DIR/$dir"
      cp -Rf "$SCRIPT_DIR/$dir/." "$TARGET_DIR/$dir/"
    fi
  done
else
  echo "目前已在目標外掛目錄執行，略過檔案複製（保留 data/settings.json）。"
fi

# 更新目標目錄的 mcp_config.json Python 指令，確保與目前環境一致
cat > "$TARGET_DIR/mcp_config.json" <<EOF
{
  "mcpServers": {
    "usage-dashboard": {
      "command": "${PYTHON_CMD}",
      "args": [
        "\${PLUGIN_ROOT}/bin/usage-server.py",
        "--data-dir",
        "\${PLUGIN_DATA}"
      ]
    }
  }
}
EOF

chmod +x "$TARGET_DIR/bin/usage-server.py" "$TARGET_DIR/install.sh" 2>/dev/null || true
if [ -f "$TARGET_DIR/sync-gdrive.sh" ]; then
  chmod +x "$TARGET_DIR/sync-gdrive.sh" 2>/dev/null || true
fi

echo ""
echo "安裝完成！外掛路徑：$TARGET_DIR"
echo "若 Antigravity 目前正在執行，可在「設定（Settings）> MCP 伺服器（MCP Servers）」重新載入 usage-dashboard_usage-dashboard，或直接對 AI 說「開啟用量儀表板」。"
