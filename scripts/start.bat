@echo off
setlocal enabledelayedexpansion

for %%I in ("%~dp0..") do set "ROOT_DIR=%%~fI"
set "BACKEND_DIR=%ROOT_DIR%\backend"
set "FRONTEND_DIR=%ROOT_DIR%\frontend"
set "UVICORN_EXE=%ROOT_DIR%\.venv\Scripts\uvicorn.exe"

if not exist "%UVICORN_EXE%" (
    echo Error: Python virtualenv uvicorn not found at "%UVICORN_EXE%".
    echo Create .venv with Python 3.11 and run: pip install -r backend\requirements.txt
    exit /b 1
)

if not exist "%FRONTEND_DIR%\package.json" (
    echo Error: Frontend package.json not found at "%FRONTEND_DIR%".
    exit /b 1
)

echo Starting Lamina servers...
echo   Frontend: http://localhost:5173
echo   Backend:  http://localhost:8000
echo Close the backend console window or press Ctrl+C in this window to stop.

start "Lamina Backend" /D "%BACKEND_DIR%" "%UVICORN_EXE%" app.main:app --reload --reload-dir app --reload-exclude "tmp/*" --port 8000

npm --prefix "%FRONTEND_DIR%" run dev
endlocal
