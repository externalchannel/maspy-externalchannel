@echo off
title 5 - SPADE field team
cd /d "%~dp0..\Spade"

if "%LOGS%"=="" set "LOGS=%~dp0..\logs"
if not exist "%LOGS%" mkdir "%LOGS%"

rem Forcing UTF-8 removes the whole class.
set PYTHONIOENCODING=utf-8
rem Python emits UTF-8 (above); without aligning the code page, the console and
rem PowerShell decode with cp850 and accented text coming from outside (Gemini's
rem answer, for example) comes out garbled. This aligns both ends.
chcp 65001 >nul
python -u field_team.py 2>&1 | powershell -NoProfile -Command "[Console]::OutputEncoding=[Text.Encoding]::UTF8; $input | Tee-Object -FilePath '%LOGS%\demo_spade.txt'"
echo.
echo [finished - press a key to close]
pause >nul
