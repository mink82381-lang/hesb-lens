@echo off
setlocal
cd /d "%~dp0"
title HESB Lens setup
set PYTHONNOUSERSITE=1
"runtime\python.exe" setup\finish_setup.py
set RESULT=%errorlevel%
if not "%1"=="/auto" pause
if "%1"=="/auto" if not "%RESULT%"=="0" pause
exit /b %RESULT%
