@echo off
title PashuSetu database
cd /d "%~dp0"
chcp 65001 >nul
mode con cols=130 lines=45
".venv\Scripts\python.exe" open_database.py
pause
