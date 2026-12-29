@echo off
chcp 65001 >nul
setlocal

set "ROOT=%~dp0"
cd /d "%ROOT%backend"
set "POMELO_HOST=0.0.0.0"
set "PYTHONIOENCODING=utf-8"

REM 若后端已在运行，直接打开浏览器，不重复起进程
netstat -ano | findstr /c:":8000 " | findstr /c:"LISTENING" >nul
if not errorlevel 1 (
    echo 检测到本机 8000 端口已有服务运行，直接为你打开页面...
    start "" "http://127.0.0.1:8000"
    exit /b 0
)

set "PYEXE="
call :try_python "%POMELO_PYTHON%"
if not defined PYEXE call :try_python "%ROOT%.venv\Scripts\python.exe"
if not defined PYEXE call :try_config_python
if not defined PYEXE call :try_python "python"
if not defined PYEXE (
    for /d %%D in ("%LOCALAPPDATA%\Doubao\User Data\sandbox_runtime\bases\*") do (
        if not defined PYEXE call :try_python "%%D\python\python.exe"
    )
)

if not defined PYEXE (
    echo 未找到带依赖的 Python，正在尝试创建本地虚拟环境并安装依赖...
    where python >nul 2>nul
    if errorlevel 1 (
        echo [错误] 未找到 Python。请先安装 Python 3.11+ 并勾选 Add to PATH。
        pause
        exit /b 1
    )
    python -m venv "%ROOT%.venv"
    set "PYEXE=%ROOT%.venv\Scripts\python.exe"
    "%PYEXE%" -m pip install -r "%ROOT%requirements.txt"
    if errorlevel 1 (
        echo [错误] 依赖安装失败，请检查网络后重试，或手动运行 pip install -r requirements.txt
        pause
        exit /b 1
    )
)

title Pomelo文创后端
echo ==========================================
echo   Pomelo文创后端启动中...
echo   使用 Python：%PYEXE%
echo   电脑访问：http://127.0.0.1:8000
echo   手机与本机连同一 Wi-Fi 时可用下面地址：
for /f "tokens=2 delims=:" %%i in ('ipconfig ^| findstr /c:"IPv4"') do for /f "tokens=1" %%j in ("%%i") do echo     http://%%j:8000
echo   提示：在公共/不信任的 Wi-Fi 下请勿用 0.0.0.0 暴露端口
echo   关闭本窗口即停止服务
echo ==========================================

"%PYEXE%" -X utf8 -u "%ROOT%run_server.py"
if errorlevel 1 pause
endlocal
exit /b 0

:try_config_python
if not exist "%ROOT%runtime_python.txt" goto :eof
set "CAND="
set /p CAND=<"%ROOT%runtime_python.txt"
if not defined CAND goto :eof
call :try_python "%CAND%"
goto :eof

:try_python
set "CAND=%~1"
if not defined CAND goto :eof
if "%CAND%"=="python" (
    where python >nul 2>nul
    if errorlevel 1 goto :eof
    python -c "import fastapi,uvicorn,python_multipart" >nul 2>nul
) else (
    if not exist "%CAND%" goto :eof
    "%CAND%" -c "import fastapi,uvicorn,python_multipart" >nul 2>nul
)
if errorlevel 1 goto :eof
set "PYEXE=%CAND%"
goto :eof