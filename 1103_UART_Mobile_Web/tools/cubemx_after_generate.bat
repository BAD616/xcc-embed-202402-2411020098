@echo off
setlocal
rem CubeMX "Project Manager -> Code Generator -> User Actions -> After Code Generation"
rem 1) restore AC6 / MicroLIB / HEX / the four hand-written modules in the uvprojx
rem 2) open the patched Keil project
rem Pass "patch-only" when testing without opening uVision.

cd /d "%~dp0.."

set "PY=%LOCALAPPDATA%\Programs\Python\Python312\python.exe"
if not exist "%PY%" set "PY=%USERPROFILE%\.dsh\dsh-runtimes\dsh-primary-runtime\dependencies\python\python.exe"

"%PY%" tools\patch_uvprojx.py > tools\cubemx_after.log 2>&1
if errorlevel 1 (
    echo patch failed, see tools\cubemx_after.log
    exit /b 1
)

if /i "%~1"=="patch-only" exit /b 0

start "" "E:\M4\UV4\UV4.exe" "%CD%\MDK-ARM\Lab7_EnvWeb.uvprojx"
exit /b 0
