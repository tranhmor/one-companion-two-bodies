@echo off
cd /d "%~dp0"
if exist ".venv-hardware\Scripts\python.exe" (
  ".venv-hardware\Scripts\python.exe" -X utf8 tools\windows_runtime.py
  pause
  exit /b
)
if not exist ".venv\Scripts\python.exe" (
  echo First run: use setup-windows.cmd
  pause
  exit /b 1
)
".venv\Scripts\python.exe" -X utf8 tools\windows_runtime.py
pause
