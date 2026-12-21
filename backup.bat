@echo off
title PashuSetu backup
cd /d "%~dp0"
chcp 65001 >nul
".venv\Scripts\python.exe" backup.py
pause
