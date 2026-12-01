@echo off
title 1 - JaCaMo (work order system)
cd /d "%~dp0..\JacamoWeb"

rem LOGS comes from start_demo.bat (one folder per run, with a timestamp).
rem The fallback allows running this script alone, without the orchestrator.
if "%LOGS%"=="" set "LOGS=%~dp0..\logs"
if not exist "%LOGS%" mkdir "%LOGS%"

rem Java NIO workaround -- see java_nio_fix.bat.
call "%~dp0java_nio_fix.bat"

rem Tee: cmd does the capture (2^>^&1) and PowerShell only duplicates the text
rem stream into the file. That way PowerShell does not run the native program and
rem does not turn stderr into ErrorRecords, which would pollute the log.
rem The .\ does not rely on cmd searching the current folder, which the
rem NoDefaultCurrentDirectoryInExePath variable turns off.
call .\gradlew.bat run --args="examples/incidents/incident.jcm" 2>&1 | powershell -NoProfile -Command "$input | Tee-Object -FilePath '%LOGS%\demo_jacamo.txt'"
echo.
echo [finished - press a key to close]
pause >nul
