@echo off
rem Double-click to make today's Short: uploads the latest settings, then opens the Kaggle notebook.
cd /d "%~dp0"
call .venv\Scripts\activate.bat
echo Uploading the latest code, settings and topic history to Kaggle...
python cloud\launch.py --no-run
if errorlevel 1 (
  echo.
  echo Upload failed - copy the lines above and send them to Claude.
  pause
  exit /b 1
)
for /f "tokens=2 delims== " %%u in ('findstr /b "kaggle_user" config.toml') do set KUSER=%%~u
start "" "https://www.kaggle.com/code/%KUSER%/shorts-daily/edit"
echo.
echo ============================================================
echo  Kaggle is opening in your browser. In the notebook:
echo   1. Right panel: Session options - Accelerator = GPU T4 x2
echo   2. Click "Run All" (or the Run button)
echo   3. Keep the tab open. The video arrives in Telegram in
echo      about 2-3 hours with Upload / Skip buttons.
echo ============================================================
pause
