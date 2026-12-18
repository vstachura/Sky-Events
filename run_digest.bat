@echo off
rem Runs the Sky Events digest. Double-click it, or pass options: run_digest.bat --site darksite
rem Add /nopause as the first option when a scheduler runs it, so the window does not wait for a key.
setlocal
chcp 65001 >nul
cd /d "%~dp0"
set "NOPAUSE="
if /i "%~1"=="/nopause" (
  set "NOPAUSE=1"
  shift
)
".venv\Scripts\python.exe" -X utf8 sky_digest.py %1 %2 %3 %4 %5 %6 %7 %8 %9
if not defined NOPAUSE pause
