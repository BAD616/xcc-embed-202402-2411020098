@echo off
setlocal
rem 以管理员身份放行手机访问所需的 TCP 8765。
rem 双击本文件，若弹出 UAC 请点“是”。

net session >nul 2>&1
if not "%errorlevel%"=="0" (
    echo 正在请求管理员权限，请在 UAC 弹窗中点击“是”...
    powershell -NoProfile -Command "Start-Process -FilePath '%~f0' -Verb RunAs"
    exit /b
)

set "PY=%LOCALAPPDATA%\Programs\Python\Python312\python.exe"

echo 清理旧的 python.exe 阻止规则...
netsh advfirewall firewall delete rule name="python.exe" >nul 2>&1

echo 放行 TCP 8765...
netsh advfirewall firewall add rule name="Lab7-8765" dir=in action=allow protocol=TCP localport=8765 profile=any

if exist "%PY%" (
    echo 放行 Python 程序...
    netsh advfirewall firewall add rule name="Lab7-Python" dir=in action=allow program="%PY%" profile=any
    netsh advfirewall firewall add rule name="Lab7-Python-8765" dir=in action=allow program="%PY%" protocol=TCP localport=8765 profile=any
) else (
    echo [警告] 未找到 %PY% ，只添加了端口规则。
)

echo.
echo 完成。手机应能访问 http://电脑IP:8765
pause
