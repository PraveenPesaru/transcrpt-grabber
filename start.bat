@echo off
setlocal

set "ROOT_DIR=%~dp0"
set "BACKEND_DIR=%ROOT_DIR%backend"
set "FRONTEND_DIR=%ROOT_DIR%frontend"

if not exist "%BACKEND_DIR%\.venv\Scripts\uvicorn.exe" (
    echo [ERROR] Backend virtual environment not found at "%BACKEND_DIR%\.venv".
    echo Run: cd meeting-transcriber\backend ^&^& python -m venv .venv ^&^& .venv\Scripts\pip install -r requirements.txt
    pause
    exit /b 1
)

if not exist "%FRONTEND_DIR%\node_modules" (
    echo [ERROR] Frontend node_modules not found at "%FRONTEND_DIR%\node_modules".
    echo Run: cd meeting-transcriber\frontend ^&^& npm install
    pause
    exit /b 1
)

if not exist "%BACKEND_DIR%\.env" if exist "%BACKEND_DIR%\.env.example" (
    copy "%BACKEND_DIR%\.env.example" "%BACKEND_DIR%\.env" >nul
)

if not exist "%FRONTEND_DIR%\.env" if exist "%FRONTEND_DIR%\.env.example" (
    copy "%FRONTEND_DIR%\.env.example" "%FRONTEND_DIR%\.env" >nul
)

echo Starting Backend on http://127.0.0.1:8000 ...
start "Meeting Transcriber - Backend" cmd /k "cd /d "%BACKEND_DIR%" && .venv\Scripts\uvicorn.exe app.main:app --host 127.0.0.1 --port 8000"

echo Starting Frontend on http://127.0.0.1:5173 ...
start "Meeting Transcriber - Frontend" cmd /k "cd /d "%FRONTEND_DIR%" && npm run dev"

echo.
echo Both servers are starting in separate windows.
echo Open http://127.0.0.1:5173 in Chrome or Microsoft Edge once both are ready.
endlocal
