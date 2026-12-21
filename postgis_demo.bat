@echo off
title PashuSetu PostGIS demo
cd /d "%~dp0"
chcp 65001 >nul
".venv\Scripts\python.exe" postgis_demo.py
pause
