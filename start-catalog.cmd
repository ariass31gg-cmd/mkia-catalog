@echo off
setlocal
cd /d "%~dp0"
if not exist "%~dp0data\temp" mkdir "%~dp0data\temp"
set "TEMP=%~dp0data\temp"
set "TMP=%TEMP%"
powershell -NoProfile -Command "try { $r=Invoke-RestMethod 'http://127.0.0.1:8765/api/state' -TimeoutSec 2; if ($null -ne $r.category_count) { Start-Process 'http://127.0.0.1:8765/'; exit 0 }; exit 1 } catch { exit 1 }"
if not errorlevel 1 exit /b 0
set "MKIA_PY=%USERPROFILE%\.cache\codex-runtimes\codex-primary-runtime\dependencies\python\python.exe"
if exist "%MKIA_PY%" (
  "%MKIA_PY%" server.py --open
  if errorlevel 1 pause
  exit /b
)
where py >nul 2>nul
if not errorlevel 1 (
  py -3.12 server.py --open
  if errorlevel 1 pause
  exit /b
)
echo Python 3.12 is required. Install Python 3.12 and run this file again.
pause
