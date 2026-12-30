@echo off
setlocal
cd /d "%~dp0"
title HESB Lens check
set PYTHONNOUSERSITE=1
"runtime\python.exe" -m hesb_lens.check
pause
