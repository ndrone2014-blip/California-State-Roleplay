@echo off
title California State Roleplay bot
cd /d "%~dp0"
if not exist .venv (echo Run setup.bat first. & pause & exit /b 1)
call .venv\Scripts\activate.bat
:loop
python main.py
echo Bot stopped. Restarting in 5 seconds (close this window to stop)...
timeout /t 5 >nul
goto loop
