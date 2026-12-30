@echo off
setlocal
cd /d "%~dp0"
title HESB Lens
set PYTHONNOUSERSITE=1
"runtime\python.exe" -m hesb_lens
if errorlevel 1 pause
