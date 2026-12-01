@echo off
title 6 - Staff roster
cd /d "%~dp0..\Maspy"

if "%LOGS%"=="" set "LOGS=%~dp0..\logs"
if not exist "%LOGS%" mkdir "%LOGS%"

set PYTHONIOENCODING=utf-8
chcp 65001 >nul
echo.
echo   STEP 2 of the demonstration: type  electrician  and press Enter.
echo   It tells the work order system ^(JaCaMo^) that the qualified
echo   electrician came ON SHIFT. JaCaMo then authorizes, on its own,
echo   the call it denied in step 1.
echo.
python staff_roster.py
echo.
echo [finished - press a key to close]
pause >nul
