@echo off
title 3 - MASPY coordinator
cd /d "%~dp0..\Maspy"

if "%LOGS%"=="" set "LOGS=%~dp0..\logs"
if not exist "%LOGS%" mkdir "%LOGS%"
if "%BOUNDARY_LOG%"=="" set "BOUNDARY_LOG=%LOGS%\boundary_log.jsonl"
rem Detailed level: the log also keeps each payload exactly as it arrived and as it
rem left, which is what boundary_report.txt shows in steps [1] and [4].
if "%BOUNDARY_LOG_LEVEL%"=="" set "BOUNDARY_LOG_LEVEL=detailed"

rem -u is mandatory here: with the output in a pipe, Python starts buffering in
rem blocks and the window would stay mute during the demonstration, printing
rem everything at once at the end. Forcing UTF-8 removes the whole class.
set PYTHONIOENCODING=utf-8
rem Python emits UTF-8 (above); without aligning the code page, the console and
rem PowerShell decode with cp850 and accented text coming from outside (Gemini's
rem answer, for example) comes out garbled. This aligns both ends.
chcp 65001 >nul
python -u incident_coordinator.py 2>&1 | powershell -NoProfile -Command "[Console]::OutputEncoding=[Text.Encoding]::UTF8; $input | Tee-Object -FilePath '%LOGS%\demo_coordinator.txt'"
echo.
echo [finished - press a key to close]
pause >nul
