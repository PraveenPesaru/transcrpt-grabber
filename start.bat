@echo off
setlocal
cd /d "%~dp0"

set "BRANCH=dev"
for /f "delims=" %%b in ('git rev-parse --abbrev-ref HEAD 2^>nul') do set "BRANCH=%%b"

set "BE_ENV_CMD="
if exist "backend\.env.%BRANCH%" (
    set "BE_ENV_CMD=set APP_ENV=%BRANCH%&& "
)

set "FE_MODE_ARG="
if exist "frontend\.env.%BRANCH%" (
    set "FE_MODE_ARG= -- --mode %BRANCH%"
)

echo Starting Meeting Transcriber (%BRANCH% environment)...

if not exist "backend\.venv\Scripts\python.exe" (
    echo [ERROR] backend\.venv\Scripts\python.exe not found.
    pause
    exit /b 1
)

if not exist "frontend\node_modules" (
    echo [ERROR] frontend\node_modules not found. Run "npm install" in frontend\ first.
    pause
    exit /b 1
)

start "Meeting Transcriber - Backend (%BRANCH%)" cmd /k "cd /d "%~dp0backend" && %BE_ENV_CMD%.venv\Scripts\python.exe -m uvicorn app.main:app --reload --host 127.0.0.1 --port 8000"
start "Meeting Transcriber - Frontend (%BRANCH%)" cmd /k "cd /d "%~dp0frontend" && npm run dev%FE_MODE_ARG%"

echo.
echo Backend:  http://127.0.0.1:8000
echo Frontend: http://localhost:5173
echo.
exit /b 0
