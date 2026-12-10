@echo off
title California State Roleplay bot - setup
cd /d "%~dp0"
where py >nul 2>nul && (set PY=py -3) || (set PY=python)
%PY% --version || (echo Python 3.11 or newer is required: https://www.python.org/downloads/ & pause & exit /b 1)
if not exist .venv %PY% -m venv .venv
call .venv\Scripts\activate.bat
python -m pip install --upgrade pip
python -m pip install -r requirements.txt
if not exist .env copy .env.example .env
if not exist config.toml copy config.example.toml config.toml
echo.
echo Setup finished. Open .env and fill in DISCORD_TOKEN and GUILD_ID, then run start.bat
pause
