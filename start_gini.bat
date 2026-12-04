@echo off
setlocal
cd /d "%~dp0"

set "PY_CMD="
if exist "%LOCALAPPDATA%\Python\bin\python.exe" (
    "%LOCALAPPDATA%\Python\bin\python.exe" -c "import sys" >nul 2>&1 && set PY_CMD="%LOCALAPPDATA%\Python\bin\python.exe"
)

if not defined PY_CMD (
    for /f "delims=" %%P in ('where python 2^>nul') do (
        if not defined PY_CMD (
            "%%P" -c "import sys" >nul 2>&1 && set PY_CMD="%%P"
        )
    )
)

if not defined PY_CMD (
    py -3 -c "import sys" >nul 2>&1 && set "PY_CMD=py -3"
)

if not defined PY_CMD (
    echo [ERROR] Python 3 was not found. Please install Python 3.10+ and try again.
    pause
    exit /b 1
)

echo Starting GINI...
%PY_CMD% launcher.py %*
if errorlevel 1 (
    echo.
    echo [ERROR] GINI stopped unexpectedly.
    pause
    exit /b 1
)
