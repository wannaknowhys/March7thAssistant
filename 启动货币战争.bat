@echo off
chcp 65001 >nul
pushd %~dp0
net session >nul 2>&1
if %errorlevel% neq 0 (
  echo [m7a] 当前不是管理员权限. 游戏自动化需要管理员输入通道,
  echo [m7a] 请右键 启动货币战争.bat 选择 以管理员身份运行.
  pause
  popd
  exit /b 1
)
set M7A_LOW_SUPERVISION=1
if not exist .venv\Scripts\python.exe (
  echo 首次运行: 用 uv 建 venv 装依赖, 需联网, 可能较慢请勿关窗口...
  where uv >nul 2>&1 && uv sync
  if not exist .venv\Scripts\python.exe (
    echo 未找到 uv, 改走 pip 备选法...
    py -3.12 -m venv .venv || python -m venv .venv
    .venv\Scripts\python.exe -m pip install --upgrade pip
    .venv\Scripts\python.exe -m pip install -r requirements.txt
  )
)
set /a FAILS=0
:loop
.venv\Scripts\python.exe main.py currencywarsloop --non-interactive
set CODE=%ERRORLEVEL%
echo [m7a] 进程退出 code=%CODE%
if %CODE%==0 goto done
set /a FAILS+=1
if %FAILS% GEQ 10 (
  echo [m7a] 连续异常退出 10 次, 停机. 看 custom\data\coin_log.jsonl 尾部.
  pause
  goto done
)
echo [m7a] 10 秒后重启接管...
timeout /t 10 /nobreak >nul
goto loop
:done
popd
