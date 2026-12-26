@echo off
setlocal
cd /d "%~dp0" || exit /b 1
if exist "secrets\jamendo" (
    echo A Jamendo Client ID is already saved. No changes made.
    pause
    exit /b 0
)
".venv\Scripts\python.exe" "setup-jamendo.py"
if errorlevel 1 (
    echo Setup failed. Check the Client ID and try again.
    pause
    exit /b 1
)
pause
