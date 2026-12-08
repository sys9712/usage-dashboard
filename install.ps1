#Requires -Version 5.1
$ErrorActionPreference = "Stop"

$ScriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$TargetDir = Join-Path $env:USERPROFILE ".gemini\config\plugins\usage-dashboard"

Write-Host "=== Antigravity 用量儀表板 (usage-dashboard) Windows 安裝／更新工具 ===" -ForegroundColor Cyan

function Find-Python3Command {
    $candidates = @(
        @{ Cmd = "python"; Args = @() },
        @{ Cmd = "python3"; Args = @() },
        @{ Cmd = "py"; Args = @("-3") }
    )
    foreach ($c in $candidates) {
        $exe = Get-Command $c.Cmd -ErrorAction SilentlyContinue
        if (-not $exe) { continue }
        try {
            $verOut = & $c.Cmd @($c.Args + @("-c", "import sys; print(sys.version_info[0])")) 2>$null
            if ($LASTEXITCODE -eq 0 -and ($verOut -as [string]).Trim() -eq "3") {
                return $c
            }
        } catch {
            continue
        }
    }
    return $null
}

$py = Find-Python3Command
if (-not $py) {
    Write-Host "錯誤：找不到可用的 Python 3（請確認已安裝 Python 3 且非 Microsoft Store 佔位捷徑）。" -ForegroundColor Red
    exit 1
}

$verString = & $py.Cmd @($py.Args + @("--version"))
Write-Host "偵測到 Python：$verString ($($py.Cmd))" -ForegroundColor Green

New-Item -ItemType Directory -Force -Path $TargetDir | Out-Null

if ((Resolve-Path $ScriptDir).Path -ne (Resolve-Path $TargetDir).Path) {
    Write-Host "正在複製外掛檔案至：$TargetDir（保留既有 data\\settings.json）"
    $files = @(
        "plugin.json", "README.md", "DEVELOPMENT.md", "USER_MANUAL.md",
        "CHANGELOG.md", "install.sh", "install.ps1", "install.bat",
        "sync-gdrive.sh", ".gitignore"
    )
    foreach ($f in $files) {
        $src = Join-Path $ScriptDir $f
        if (Test-Path $src) {
            Copy-Item -Force $src (Join-Path $TargetDir $f)
        }
    }
    foreach ($d in @("assets", "bin", "ui")) {
        $srcDir = Join-Path $ScriptDir $d
        if (Test-Path $srcDir) {
            $dstDir = Join-Path $TargetDir $d
            New-Item -ItemType Directory -Force -Path $dstDir | Out-Null
            Copy-Item -Force -Recurse (Join-Path $srcDir "*") $dstDir
        }
    }
}

$serverArgs = @()
if ($py.Args.Count -gt 0) {
    $serverArgs += $py.Args
}
$serverArgs += "`${PLUGIN_ROOT}/bin/usage-server.py"
$serverArgs += "--data-dir"
$serverArgs += "`${PLUGIN_DATA}"

$mcpObj = [ordered]@{
    mcpServers = [ordered]@{
        "usage-dashboard" = [ordered]@{
            command = $py.Cmd
            args = $serverArgs
        }
    }
}
$mcpJson = $mcpObj | ConvertTo-Json -Depth 5
[System.IO.File]::WriteAllText((Join-Path $TargetDir "mcp_config.json"), $mcpJson + "`n", (New-Object System.Text.UTF8Encoding($false)))

Write-Host ""
Write-Host "安裝完成！外掛已就緒：$TargetDir" -ForegroundColor Green
Write-Host "請在 Antigravity 主介面左側「自訂（Customizations）> MCP 伺服器（MCP Servers）」重新整理，或直接說「開啟用量儀表板」。"
