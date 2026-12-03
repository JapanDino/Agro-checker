@echo off
setlocal
cd /d "%~dp0"
if exist ".venv\Scripts\python.exe" (
  ".venv\Scripts\python.exe" -X utf8 scripts\start_scouting.py %*
) else (
  py -3.13 -X utf8 scripts\start_scouting.py %*
)
if errorlevel 1 (
  echo.
  echo Startup failed. See the message above and docs\NEW_LAPTOP.md.
  pause
  exit /b 1
)
