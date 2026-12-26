@echo off
setlocal
cd /d "%~dp0"
title HESB Lens setup
echo Setting up HESB Lens. This needs the internet once and can take several minutes.
echo.
where py >nul 2>nul
if errorlevel 1 goto nopython
py -3.12 --version >nul 2>nul
if errorlevel 1 goto nopython
if not exist ".venv\Scripts\python.exe" py -3.12 -m venv .venv
if errorlevel 1 goto failed
".venv\Scripts\python.exe" -m pip install --disable-pip-version-check -r requirements.txt
if errorlevel 1 goto failed
echo.
echo Setup is finished. Next, open CHECK.cmd to test the AI.
pause
exit /b 0
:nopython
echo Python 3.12 was not found. Install it from https://www.python.org/downloads/ and run SETUP.cmd again.
pause
exit /b 1
:failed
echo.
echo Setup did not finish. Check your internet connection, then run SETUP.cmd again.
pause
exit /b 1
