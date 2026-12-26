@echo off
setlocal
cd /d "%~dp0"
title HESB Lens
if not exist ".venv\Scripts\python.exe" (
  echo Please run SETUP.cmd first.
  pause
  exit /b 1
)
".venv\Scripts\python.exe" -m hesb_lens
if errorlevel 1 pause
