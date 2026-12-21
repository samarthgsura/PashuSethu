@echo off
title PashuSetu SMS setup
cd /d "%~dp0"
".venv\Scripts\python.exe" setup_sms.py
echo.
pause
