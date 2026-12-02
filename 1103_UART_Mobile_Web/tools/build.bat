@echo off
rem ---------------------------------------------------------------------------
rem Rebuild Lab7_EnvWeb with the Keil command line compiler.
rem
rem UV4 must be started with the MDK-ARM folder as working directory and the
rem project given as a RELATIVE path: the absolute path of this project contains
rem non ASCII characters and UV4 would fail with exit code 41 while trying to
rem open it.
rem ---------------------------------------------------------------------------
setlocal

set UV4=E:\M4\UV4\UV4.exe
set HERE=%~dp0
set MDK=%HERE%..\MDK-ARM

if not exist "%UV4%" (
  echo [error] UV4.exe not found at %UV4%
  exit /b 1
)

pushd "%MDK%"
rem no -j0: the parallel build races with the creation of the output folder and
rem logs spurious "C3904U: Could not open via file" messages
"%UV4%" -r Lab7_EnvWeb.uvprojx -o build.log
set RC=%ERRORLEVEL%
popd

echo.
echo UV4 exit code: %RC%
type "%MDK%\build.log"

exit /b %RC%
