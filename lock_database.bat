@echo off
title Lock the PashuSetu database
cd /d "%~dp0"
chcp 65001 >nul
".venv\Scripts\python.exe" lock_database.py
pause
