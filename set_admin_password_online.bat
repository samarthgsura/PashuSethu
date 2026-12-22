@echo off
title PashuSetu online admin password
cd /d "%~dp0"
".venv\Scripts\python.exe" set_admin_password.py --online
pause
