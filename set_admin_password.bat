@echo off
title PashuSetu admin password
cd /d "%~dp0"
".venv\Scripts\python.exe" set_admin_password.py
pause
