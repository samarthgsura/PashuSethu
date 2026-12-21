@echo off
title PashuSetu offline sync demo
cd /d "%~dp0"
chcp 65001 >nul
mode con cols=110 lines=70
".venv\Scripts\python.exe" sync_demo.py
pause
