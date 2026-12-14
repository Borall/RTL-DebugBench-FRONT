@echo off
setlocal
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
    python -m venv .venv || goto failed
)
".venv\Scripts\python.exe" -c "from importlib.metadata import version; assert all(version(n)==v for n,v in (x.strip().split('==') for x in open('requirements.txt') if x.strip()))" 2>nul
if errorlevel 1 (
    ".venv\Scripts\python.exe" -m pip install -r requirements.txt || goto failed
)
".venv\Scripts\python.exe" serve.py || goto failed
exit /b 0
:failed
echo Startup failed. Check Python 3.11+ and the error above.
pause
exit /b 1
