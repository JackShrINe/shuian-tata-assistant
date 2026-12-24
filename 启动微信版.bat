@echo off
cd /d "%~dp0"
python app.py --wechat
if errorlevel 1 pause
