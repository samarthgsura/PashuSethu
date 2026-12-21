@echo off
title PashuSetu API
cd /d "%~dp0"

echo ============================================
echo   PashuSetu API - starting...
echo ============================================

rem 1. Is the virtual environment there?
if not exist ".venv\Scripts\python.exe" (
    echo [X] .venv not found. First run:
    echo     python -m venv .venv
    echo     .venv\Scripts\python -m pip install -r requirements.txt
    pause
    exit /b 1
)

rem 2. Is PostgreSQL running?
sc query postgresql-x64-19 | find "RUNNING" >nul
if errorlevel 1 (
    echo [!] PostgreSQL is not running. Trying to start it...
    net start postgresql-x64-19 >nul 2>&1
    if errorlevel 1 (
        echo [X] Could not start PostgreSQL. Right-click this file and choose
        echo     "Run as administrator", or start "postgresql-x64-19" in Services.
        pause
        exit /b 1
    )
)
echo [OK] PostgreSQL is running

rem 3. Open the test page a few seconds after the server starts.
start "" /b cmd /c "timeout /t 4 /nobreak >nul & start http://127.0.0.1:8000/docs"

echo [OK] Server at http://127.0.0.1:8000   (test page: /docs)
echo      Press Ctrl+C in this window to stop it.
echo.
".venv\Scripts\python.exe" -m uvicorn app.main:app          --port 8000

echo.
echo Server stopped.
pause
