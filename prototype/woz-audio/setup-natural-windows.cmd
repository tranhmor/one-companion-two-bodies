@echo off
cd /d "%~dp0"
if not exist ".venv-hardware\Scripts\python.exe" (
  py -3.10 -m venv .venv-hardware
  if errorlevel 1 exit /b 1
)
".venv-hardware\Scripts\python.exe" -m pip install --index-url https://pypi.org/simple -r requirements-lock-windows-py310.txt
if errorlevel 1 goto failed
".venv-hardware\Scripts\python.exe" -X utf8 tools\setup_natural_voice.py
if errorlevel 1 goto failed
echo Natural Chinese voice is ready. Use start-windows.cmd.
pause
exit /b 0
:failed
echo Setup failed. Keep this window and check the error above.
pause
exit /b 1
