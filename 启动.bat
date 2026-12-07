@echo off
chcp 65001 >nul
cd /d "%~dp0"
echo Starting 000123 bot (source mode)...
echo Logs also written to logs\bot.log
echo.
python bot.py
echo.
echo ============================================
echo Bot exited with code %errorlevel%
echo If you see "WinError 10048", another instance is already using port 8080.
echo ============================================
pause
