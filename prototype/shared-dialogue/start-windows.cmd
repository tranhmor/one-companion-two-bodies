@echo off
cd /d "%~dp0"
set "DIALOGUE_PYTHON=.venv-hardware\Scripts\python.exe"
if not exist "%DIALOGUE_PYTHON%" set "DIALOGUE_PYTHON=..\woz-audio\.venv-hardware\Scripts\python.exe"
if not exist "%DIALOGUE_PYTHON%" set "DIALOGUE_PYTHON=.venv\Scripts\python.exe"
if not exist "%DIALOGUE_PYTHON%" set "DIALOGUE_PYTHON=..\woz-audio\.venv\Scripts\python.exe"
if not exist "%DIALOGUE_PYTHON%" (
  echo Prepare the pinned environment using the sibling woz-audio setup instructions first.
  pause
  exit /b 1
)
"%DIALOGUE_PYTHON%" -X utf8 tools\windows_runtime.py --mode workshop --port 8766
pause
