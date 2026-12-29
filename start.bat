@echo off
cd /d "%~dp0"
if not exist .venv\Scripts\python.exe (
  echo Run setup.bat first.
  pause
  exit /b 1
)
echo Chat http://127.0.0.1:3000   Operator http://127.0.0.1:3000/operator
.venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 3000 --no-access-log --no-proxy-headers
pause
