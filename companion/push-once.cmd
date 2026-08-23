@echo off
setlocal
call .venv\Scripts\activate.bat
python codex_epd.py --once --force
pause
