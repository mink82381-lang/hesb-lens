@echo off
setlocal
cd /d "%~dp0"
title HESB Lens accuracy test
if not exist ".venv\Scripts\python.exe" (
  echo Please run SETUP.cmd first.
  pause
  exit /b 1
)
".venv\Scripts\python.exe" -m hesb_lens.evaluate receipts-30-items\images receipts-30-items\labels
pause
