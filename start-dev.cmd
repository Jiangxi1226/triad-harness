@echo off
cd /d "%~dp0"
if not exist ".venv\Scripts\pythonw.exe" (
  echo 缺少虚拟环境，请先运行 bootstrap.ps1
  pause
  exit /b 1
)
start "" ".venv\Scripts\pythonw.exe" "tools\dev_up.py"
exit /b 0
