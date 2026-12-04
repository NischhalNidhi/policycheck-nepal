@echo off
cd /d "%~dp0"
set PLAYWRIGHT_BROWSERS_PATH=%~dp0.browsers
".venv\Scripts\python.exe" run.py
