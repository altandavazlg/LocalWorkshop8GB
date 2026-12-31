@echo off
rem Checks this computer. With --install it also installs what is missing.
rem Only needs Windows; everything else is found or explained.
setlocal
title Local AI Workshop setup
set "SCRIPT=%~dp0workspace\setup_env.py"
set "PY=%LOCALAPPDATA%\LocalAIWorkshop\app\env\Scripts\python.exe"
if exist "%PY%" goto own
where uv >nul 2>&1
if not errorlevel 1 goto uv
set "UV=%LOCALAPPDATA%\Microsoft\WinGet\Links\uv.exe"
if exist "%UV%" goto winget_uv
rem Run python, do not just look for it: Windows has a python.exe that only opens the Store.
python -c "import sys; sys.exit(sys.version_info < (3, 10))" >nul 2>&1
if not errorlevel 1 goto python

echo This computer needs "uv", a small tool that installs Python for this program only.
echo Run this in a terminal, then start setup_workshop.cmd again:
echo.
echo     winget install --id astral-sh.uv -e
echo.
pause
exit /b 1

:own
"%PY%" "%SCRIPT%" %*
goto end
:uv
uv run --no-project --python 3.12 "%SCRIPT%" %*
goto end
:winget_uv
"%UV%" run --no-project --python 3.12 "%SCRIPT%" %*
goto end
:python
python "%SCRIPT%" %*
:end
set "RESULT=%errorlevel%"
rem Keep the window open when it was started by a double click.
echo %cmdcmdline% | find /i "/c" >nul && pause
exit /b %RESULT%
