@echo off
setlocal
python.exe "%~dp0panel.py" --abrir
if errorlevel 1 pause
