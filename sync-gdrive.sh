#!/usr/bin/env bash
set -euo pipefail

# 將本機 usage-dashboard 專案與安裝包同步至 Google Drive「AI專案 / 用量儀表板」資料夾
FOLDER_ID="${1:-1oEO4wZpDvjNO2VM8R5nN4T2367omNvva}"
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

if ! command -v gdrive >/dev/null 2>&1; then
  echo "錯誤：找不到 gdrive CLI，請先確認已安裝並登入 Google Drive 外掛。" >&2
  exit 1
fi

VERSION="$(python3 -c "import json, pathlib; print(json.loads((pathlib.Path('${SCRIPT_DIR}')/'plugin.json').read_text())['version'])")"
ZIP_PATH="/tmp/usage-dashboard-v${VERSION}.zip"

echo "正在打包 ${SCRIPT_DIR} -> ${ZIP_PATH} ..."
python3 - <<PY
import pathlib, zipfile

root = pathlib.Path("${SCRIPT_DIR}")
out_zip = pathlib.Path("${ZIP_PATH}")
exclude_dirs = {".git", "__pycache__", "data"}
exclude_exts = {".pyc", ".pyo", ".zip"}

with zipfile.ZipFile(out_zip, "w", zipfile.ZIP_DEFLATED) as zf:
    for p in sorted(root.rglob("*")):
        rel = p.relative_to(root)
        if any(part in exclude_dirs for part in rel.parts):
            continue
        if p.is_file() and p.suffix not in exclude_exts:
            zf.write(p, pathlib.Path("usage-dashboard") / rel)
PY

echo "正在同步檔案至 Google Drive 資料夾 (${FOLDER_ID}) ..."
python3 - <<PY
import json, pathlib, subprocess, time

folder_id = "${FOLDER_ID}"
root = pathlib.Path("${SCRIPT_DIR}")
zip_path = pathlib.Path("${ZIP_PATH}")

def run_gdrive(args):
    for attempt in range(3):
        p = subprocess.run(["gdrive", *args], capture_output=True, text=True)
        if p.returncode == 0:
            return p.stdout
        if "rateLimitExceeded" in p.stderr or "403" in p.stderr:
            time.sleep(5)
            continue
        raise RuntimeError(f"gdrive {' '.join(args)} failed: {p.stderr}")
    raise RuntimeError(f"gdrive {' '.join(args)} exceeded retries")

def list_children(parent_id):
    out = run_gdrive(["readonly", "ls", parent_id, "--max", "100", "--json"])
    items = json.loads(out) if out.strip() else []
    return {item["name"]: item for item in items}

def ensure_folder(name, parent_id):
    children = list_children(parent_id)
    if name in children:
        return children[name]["id"]
    out = run_gdrive(["mutate", "mkdir", name, "--parent", parent_id, "--json"])
    return json.loads(out)["id"]

def upsert_file(local_path, parent_id, mime_type=None):
    children = list_children(parent_id)
    name = local_path.name
    time.sleep(0.45)
    if name in children:
        args = ["mutate", "update", children[name]["id"], str(local_path)]
    else:
        args = ["mutate", "upload", str(local_path), "--parent", parent_id]
    if mime_type:
        args.extend(["--mime-type", mime_type])
    run_gdrive(args)
    print("  已同步:", name)

for doc in ("README.md", "DEVELOPMENT.md", "USER_MANUAL.md", "CHANGELOG.md", "DESIGN_LOG.md"):
    p = root / doc
    if p.exists():
        upsert_file(p, folder_id, "text/markdown")

upsert_file(zip_path, folder_id, "application/zip")

src_root_id = ensure_folder("usage-dashboard", folder_id)
top_files = [
    ("plugin.json", "application/json"),
    ("mcp_config.json", "application/json"),
    ("README.md", "text/markdown"),
    ("DEVELOPMENT.md", "text/markdown"),
    ("USER_MANUAL.md", "text/markdown"),
    ("CHANGELOG.md", "text/markdown"),
    ("DESIGN_LOG.md", "text/markdown"),
    ("install.sh", "text/x-shellscript"),
    ("install.ps1", "text/plain"),
    ("install.bat", "text/plain"),
    ("sync-gdrive.sh", "text/x-shellscript"),
    (".gitignore", "text/plain"),
]
for fname, mime in top_files:
    p = root / fname
    if p.exists():
        upsert_file(p, src_root_id, mime)

for sub, mime_map in (
    ("assets", {".svg": "image/svg+xml"}),
    ("bin", {".py": "text/x-python"}),
    ("ui", {".html": "text/html"}),
):
    sub_dir = root / sub
    if not sub_dir.exists():
        continue
    sub_id = ensure_folder(sub, src_root_id)
    for f in sorted(sub_dir.iterdir()):
        if f.is_file() and f.suffix not in (".pyc", ".pyo"):
            upsert_file(f, sub_id, mime_map.get(f.suffix))
PY

rm -f "$ZIP_PATH"
echo "全部資料已同步完成！"
