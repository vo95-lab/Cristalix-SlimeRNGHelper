@echo off
chcp 65001 > nul
cd /d "%~dp0"
python slimeRNG.py --test-sound
pause
