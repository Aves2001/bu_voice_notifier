@echo off
chcp 65001 > nul
title BU Voice Notifier Bot
cd /d "%~dp0"
python bootstrap.py
pause
