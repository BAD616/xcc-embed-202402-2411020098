@echo off
rem ---------------------------------------------------------------------------
rem Keep the board clock aligned with this PC.
rem
rem   sync_time.bat             -> sync every 600 s
rem   sync_time.bat 60          -> sync every 60 s
rem   sync_time.bat 600 COM7    -> sync every 600 s on a fixed port
rem
rem Ctrl+C stops the loop and prints the acknowledge statistics.
rem ---------------------------------------------------------------------------
setlocal
chcp 65001 >nul
cd /d "%~dp0"

set "INTERVAL=%~1"
if "%INTERVAL%"=="" set "INTERVAL=600"

set "PORTOPT=--auto-port"
if not "%~2"=="" set "PORTOPT=--port %~2"

where py >nul 2>&1
if %errorlevel%==0 (
    py -3 pc_set_time.py %PORTOPT% --now --sync-every %INTERVAL%
) else (
    python pc_set_time.py %PORTOPT% --now --sync-every %INTERVAL%
)

pause
