@echo off
setlocal
cd /d "%~dp0"
title HESB Lens
if not exist ".venv\Scripts\pythonw.exe" (
  echo Please run SETUP.cmd first.
  pause
  exit /b 1
)
".venv\Scripts\python.exe" -c "import webview" >nul 2>nul
if not errorlevel 1 goto open
echo Getting the part that shows HESB Lens in its own window. This needs the internet once.
".venv\Scripts\python.exe" -m pip install --disable-pip-version-check -q pywebview==6.2.1 pythonnet==3.2.1
:open
start "" ".venv\Scripts\pythonw.exe" -m hesb_lens
