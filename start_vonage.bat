@echo off
setlocal
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
  echo Run setup.bat first.
  pause
  exit /b 1
)
for %%F in (app\config.py app\worker.py app\providers\vonage_provider.py tools\vonage_start.py) do (
  if not exist "%%F" (
    echo Missing %%F. Copy the Vonage update into the MK Family folder.
    pause
    exit /b 1
  )
)
findstr /C:"VONAGE_TESTERS" app\config.py >nul || goto incomplete
findstr /C:"vonage_provider" app\worker.py >nul || goto incomplete
".venv\Scripts\python.exe" -X utf8 -m tools.vonage_start
pause
exit /b
:incomplete
echo Replace both app\config.py and app\worker.py from the Vonage update.
pause
exit /b 1
