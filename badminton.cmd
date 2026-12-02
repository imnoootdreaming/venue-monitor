@echo off
setlocal
where.exe uv.exe >nul 2>nul
if errorlevel 1 (
    echo Install uv first: https://docs.astral.sh/uv/getting-started/installation/
    exit /b 1
)
if "%~1"=="" goto setup
if /i "%~1"=="setup" goto setup
if /i "%~1"=="bind" goto bind
uv run --locked --project "%~dp0." python "%~dp0monitor.py" %*
exit /b %errorlevel%
:setup
uv sync --locked --project "%~dp0."
exit /b %errorlevel%
:bind
uv run --locked --group binding --project "%~dp0." python "%~dp0monitor.py" %*
exit /b %errorlevel%
