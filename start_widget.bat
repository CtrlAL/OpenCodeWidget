@echo off
setlocal

set "WIDGET_PY=%~dp0widget.py"
set "VENV_PYTHONW=%USERPROFILE%\.config\opencode\widget\.venv\Scripts\pythonw.exe"

if exist "%VENV_PYTHONW%" (
    start "" "%VENV_PYTHONW%" "%WIDGET_PY%"
    exit /b 0
)

where pyw.exe >nul 2>&1
if not errorlevel 1 (
    start "" pyw.exe "%WIDGET_PY%"
    exit /b 0
)

where pythonw.exe >nul 2>&1
if not errorlevel 1 (
    start "" pythonw.exe "%WIDGET_PY%"
    exit /b 0
)

echo The private widget environment is missing: "%VENV_PYTHONW%"
echo Run Install-Widget.ps1, or install Python 3.10+ with PySide6.
pause
exit /b 1
