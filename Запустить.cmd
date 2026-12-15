@echo off
cd /d "%~dp0"
set "PYTHONPATH=%CD%\src;%CD%"
set "PYTHONDONTWRITEBYTECODE=1"
if exist ".venv\Scripts\python.exe" (
 ".venv\Scripts\python.exe" -m erasemap.cli live dashboard --open
) else (
 py -3 -m erasemap.cli live dashboard --open
)
if errorlevel 1 pause
