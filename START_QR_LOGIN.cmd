@echo off
chcp 65001 >nul
cd /d "%~dp0"
".venv\Scripts\python.exe" -m craft_hunter.local_qr_login
echo.
pause
