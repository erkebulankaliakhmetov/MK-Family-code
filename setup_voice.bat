@echo off
setlocal
cd /d "%~dp0"
if not exist .venv\Scripts\python.exe goto missing
echo Installing speech libraries and checking Whisper large-v3-turbo. Lite may download up to 1.62 GB once...
.venv\Scripts\python.exe -X utf8 -m tools.install_deps --voice || goto problem
.venv\Scripts\python.exe -m tools.voice_setup || goto problem
pause
exit /b 0
:missing
echo Run setup.bat first.
pause
exit /b 1
:problem
echo Check Python 3.12 x64, Microsoft VC++ x64 runtime and disk space. Lite requires internet.
echo Text chat still works.
pause
exit /b 1
