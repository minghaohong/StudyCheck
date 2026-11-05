@echo off
set "SCRIPT=%~dp0.tools\account-switch-gui.ps1"
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%SCRIPT%"
if errorlevel 1 pause
