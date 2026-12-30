@echo off
setlocal
cd /d "%~dp0"
title Jobpilot - Local job search
if not exist ".venv\Scripts\python.exe" goto bundled
".venv\Scripts\python.exe" -c "import fastapi, httpx, playwright, multipart, uvicorn, pypdf, defusedxml" >nul 2>&1
if errorlevel 1 goto bundled
set "JOBPILOT_PYTHON=.venv\Scripts\python.exe"
goto run

:bundled
if not exist "runtime\python.exe" goto install
"runtime\python.exe" -c "import fastapi, httpx, playwright, multipart, uvicorn, pypdf, defusedxml" >nul 2>&1
if errorlevel 1 goto install
set "JOBPILOT_PYTHON=runtime\python.exe"

:run
echo Jobpilot is starting at http://127.0.0.1:8741/
echo Keep this window open. Press Ctrl+C to stop.
"%JOBPILOT_PYTHON%" app.py
if errorlevel 1 pause
exit /b

:install
echo Install Python 3.12 x64, then run:
echo py -3.12 -m venv .venv
echo .venv\Scripts\python.exe -m pip install -r requirements.txt
pause
exit /b 1
