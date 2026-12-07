@echo off
rem Double-click this when the Telegram bot says your YouTube login expired.
cd /d "%~dp0"
call .venv\Scripts\activate.bat
python cloud\setup_helper.py --youtube-only
echo.
pause
