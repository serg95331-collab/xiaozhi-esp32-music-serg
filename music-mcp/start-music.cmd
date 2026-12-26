@echo off
setlocal
cd /d "%~dp0" || exit /b 1
if not exist ".venv\Scripts\python.exe" (
    echo Python environment missing. See README.md.
    exit /b 1
)
set "DEDICATED_ROUTE=0"
if /i "%~1"=="--dedicated" set "DEDICATED_ROUTE=1"
if not "%DEDICATED_ROUTE%"=="1" (
    echo Only for a private agent with one owner and one device.
    echo If confirmed, run start-music.cmd --dedicated
    exit /b 1
)
echo Starting music server. Press Ctrl+C to stop.
".venv\Scripts\python.exe" server.py --local-settings
exit /b %errorlevel%
