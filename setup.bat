@echo off
setlocal
cd /d "%~dp0"
if exist .venv\Scripts\python.exe goto deps
py -3.12 -m venv .venv && goto deps
if exist offline goto problem
py -3.11 -m venv .venv || goto problem
:deps
.venv\Scripts\python.exe -X utf8 -m tools.install_deps || goto problem
if not exist .env copy /y .env.example .env
.venv\Scripts\python.exe -m app.menu || goto problem
findstr /R "^ADMIN_PASSWORD_HASH=." .env >nul
if errorlevel 1 .venv\Scripts\python.exe -m app.password || goto problem
.venv\Scripts\python.exe -m tools.check || goto problem
if /i "%~1"=="all" goto all
echo Setup complete. Run start.bat
pause
exit /b 0
:all
call setup_voice.bat
exit /b %errorlevel%
:problem
echo Check Python 3.12 x64 and the error above. Lite requires internet.
pause
exit /b 1
