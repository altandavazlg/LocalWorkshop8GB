@echo off
rem Starts the program and Ollama. Both are reachable from this PC only.
rem Close this window to stop them.
setlocal
title Local AI Workshop
set "PY=%LOCALAPPDATA%\LocalAIWorkshop\app\env\Scripts\python.exe"
if not exist "%PY%" (
    echo The program has not been set up on this computer yet. Run setup_workshop.cmd first.
    pause
    exit /b 1
)
cd /d "%~dp0workspace"
"%PY%" -m app --open
if errorlevel 1 pause
endlocal
