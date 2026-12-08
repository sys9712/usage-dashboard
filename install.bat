@echo off
chcp 65001 >nul
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0install.ps1"
if errorlevel 1 (
  echo.
  echo 安裝過程發生錯誤，請檢查上方訊息。
  pause
  exit /b 1
)
echo.
pause
