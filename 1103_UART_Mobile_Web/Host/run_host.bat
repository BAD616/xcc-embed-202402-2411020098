@echo off
setlocal
cd /d "%~dp0"

rem Prefer the Python 3.12 installed for this lab, then PATH.
set "PY=%LOCALAPPDATA%\Programs\Python\Python312\python.exe"
if exist "%PY%" (
    "%PY%" lab7_host.py %*
    goto :done
)

python -c "import sys" >nul 2>nul
if %errorlevel%==0 (
    python lab7_host.py %*
    goto :done
)

py -3 -c "import sys" >nul 2>nul
if %errorlevel%==0 (
    py -3 lab7_host.py %*
    goto :done
)

echo.
echo Python 3.10+ was not found.
echo Install it from https://www.python.org/downloads/ and tick
echo "Add python.exe to PATH", then run this file again.
echo No pyserial is required on Windows.
echo.
pause

:done
endlocal
