@echo off
cd /d "%~dp0"
powershell -NoProfile -ExecutionPolicy Bypass -File restart.ps1
timeout /t 3 >nul
