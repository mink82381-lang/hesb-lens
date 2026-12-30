@echo off
setlocal
cd /d "%~dp0"
title HESB Lens faster AI
echo This downloads a faster build of the same AI once (about 3.5 GB). Your present AI stays.
echo.
where ollama >nul 2>nul
if errorlevel 1 goto noollama
ollama pull hf.co/unsloth/Qwen3.5-4B-MTP-GGUF:Q4_K_M
if errorlevel 1 goto failed
ollama create hesb-qwen3.5-mtp -f tools\faster-ai.Modelfile
if errorlevel 1 goto failed
echo.
echo Finished. Close HESB Lens and open START.cmd again. It uses the faster AI by itself.
pause
exit /b 0
:noollama
echo Ollama was not found. Open or install Ollama, then try again.
pause
exit /b 1
:failed
echo.
echo It did not finish. HESB Lens still works with the present AI. Check your internet connection and try again.
pause
exit /b 1
