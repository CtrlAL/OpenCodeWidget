@echo off
setlocal

where pyw.exe >nul 2>&1
if not errorlevel 1 (
    start "" pyw.exe "%~dp0widget.py"
    exit /b 0
)

where pythonw.exe >nul 2>&1
if not errorlevel 1 (
    start "" pythonw.exe "%~dp0widget.py"
    exit /b 0
)

echo Python with tkinter was not found.
echo Install Python 3.10 or newer and enable the Python launcher.
pause
exit /b 1
