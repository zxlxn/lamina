@echo off
setlocal enabledelayedexpansion

for %%I in ("%~dp0..") do set "ROOT_DIR=%%~fI"
set "TMP_DIR=%ROOT_DIR%\tmp"

netstat -ano | findstr ":8000 " | findstr "LISTENING" >nul 2>&1
if %errorlevel%==0 (
    echo Error: Lamina backend seems to be running on port 8000.
    echo Please stop the running server before cleaning cache.
    exit /b 1
)

netstat -ano | findstr ":5173 " | findstr "LISTENING" >nul 2>&1
if %errorlevel%==0 (
    echo Error: Lamina frontend seems to be running on port 5173.
    echo Please stop the running server before cleaning cache.
    exit /b 1
)

for %%D in (cache jobs exports uploads) do (
    if exist "%TMP_DIR%\%%D" (
        rmdir /s /q "%TMP_DIR%\%%D"
    )
    mkdir "%TMP_DIR%\%%D"
)

echo Cleaned Lamina tmp directories ^(cache, jobs, exports, uploads^).
endlocal
