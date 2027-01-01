@echo off
setlocal
cd /d "%~dp0" || exit /b 1
chcp 65001 >nul
if exist ".venv\Scripts\python.exe" (
 ".venv\Scripts\python.exe" -I -S -X utf8 scripts\check_results.py
) else if defined CI (
 python -I -S -X utf8 scripts\check_results.py
) else (
 py -3 -I -S -X utf8 scripts\check_results.py
)
set "result=%errorlevel%"
if not defined CI pause
exit /b %result%
