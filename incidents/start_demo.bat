@echo off
setlocal enabledelayedexpansion

echo =========================================================
echo   Full demonstration - Incident Coordination
echo   Urban Power Grid (JaCaMo + JADE + SPADE + MASPY)
echo =========================================================
echo.

if not exist "%~dp0Maspy\.env" (
    echo WARNING: Maspy\.env not found.
    echo          Free-text input will fail without GEMINI_API_KEY.
    echo.
)
if not exist "%~dp0Jade\bin\power_grid\IncidentProvider.class" (
    echo WARNING: JADE does not seem to be compiled. Before continuing, run:
    echo          cd Jade
    echo          javac -cp "lib/jade-4.3.jar" -d bin src/power_grid/IncidentProvider.java
    echo.
)

echo This will open 6 windows, in order, with pauses between them:
echo   1 - JaCaMo        2 - JADE        3 - MASPY coordinator
echo   4 - Call input                   5 - SPADE team
echo   6 - Staff roster
echo.
echo A 4-step script, typed in the "4 - Input" window:
echo   1) any call             -^> DENIED (no qualified electrician)
echo   2) in window 6: the command "electrician" -^> puts the qualified
echo                              electrician ON SHIFT; JaCaMo then
echo                              authorizes the call of step 1 on its own
echo   3+4) the command: pair  -^> two calls in sequence: the 1st goes
echo                              to the in-house team (SPADE), the 2nd
echo                              is refused and goes to auction in JADE
echo.
pause

rem --- free ports -------------------------------------------------------------
rem A leftover from a previous run is worse than it looks: the probe on port 8080
rem would succeed at once, the new Gradle would fail with a conflict and the calls
rem would go to the OLD instance. Better to stop here, with the cause on screen.
set "BUSY="
netstat -ano | findstr /R /C:":8080 .*LISTENING" >nul 2>&1
if not errorlevel 1 set "BUSY=8080 (jacamo-rest)"
netstat -ano | findstr /R /C:":2181 .*LISTENING" >nul 2>&1
if not errorlevel 1 set "BUSY=!BUSY! 2181 (JaCaMo platform)"
netstat -ano | findstr /R /C:":9200 .*LISTENING" >nul 2>&1
if not errorlevel 1 set "BUSY=!BUSY! 9200 (MASPY channel)"
netstat -ano | findstr /R /C:":7778 .*LISTENING" >nul 2>&1
if not errorlevel 1 set "BUSY=!BUSY! 7778 (JADE HTTP-MTP)"
netstat -ano | findstr /R /C:":1099 .*LISTENING" >nul 2>&1
if not errorlevel 1 set "BUSY=!BUSY! 1099 (JADE platform)"
netstat -ano | findstr /R /C:":9201 .*LISTENING" >nul 2>&1
if not errorlevel 1 set "BUSY=!BUSY! 9201 (MASPY HTTP-MTP ACC)"
rem Since the native version SPADE talks over XMPP, through its embedded server on 5222.
netstat -ano | findstr /R /C:":5222 .*LISTENING" >nul 2>&1
if not errorlevel 1 set "BUSY=!BUSY! 5222 (SPADE XMPP server)"

if not "!BUSY!"=="" (
    echo.
    echo ERROR: something is already listening on: !BUSY!
    echo.
    echo A process was left over from a previous run. Close the 5 windows
    echo and run this again. To find the PID:
    echo     netstat -ano ^| findstr ":8080 :2181 :9200 :9201 :7778 :1099 :5222"
    echo and then: taskkill /PID ^<pid^> /F
    echo.
    pause
    exit /b 1
)

rem --- one log folder per run -------------------------------------------------
rem Fixed names collide: if a window from the previous run is still open, the file
rem is locked and the capture dies before it starts.
for /f %%i in ('powershell -NoProfile -Command "Get-Date -Format yyyyMMdd_HHmmss"') do set "STAMP=%%i"
set "LOGS=%~dp0logs\demo_%STAMP%"
set "BOUNDARY_LOG=%LOGS%\boundary_log.jsonl"
if not exist "%~dp0logs" mkdir "%~dp0logs"
mkdir "%LOGS%"
echo Logs of this run: %LOGS%

rem --- step 4 window ---------------------------------------------------------- Step 4
rem only exists if the 2nd call arrives WHILE the team is executing the 1st. In the
rem 15:38 run the team finished at 15:42:41 and the next call only arrived at 15:43:11
rem -- it went through Plan A, and the JADE auction did not happen.
rem
rem 60s still was not enough: in the 16:07 run the 3rd call only arrived after the team
rem had finished. The time here is simulated and arbitrary, so there is no reason for
rem it to be tight -- 120s takes the rush away from the operator.
set SPADE_EXECUTION_TIME_S=60
set FIELD_TEAM_DEADLINE_S=180

echo.
echo [1/6] Opening JaCaMo (work order system)...
start "1 - JaCaMo" "%~dp0scripts\1_jacamo.bat"

echo.
echo Waiting for jacamo-rest to come up (up to 8 minutes)...
echo (The first run downloads dependencies and takes longer.)
echo.
rem JaCaMo is on the CRITICAL PATH: the coordinator opens a ticket in it and only
rem acts after the authorization. A fixed wait does not work - Gradle takes from
rem seconds to minutes. Probing the port does not depend on any log buffer and it is
rem what actually matters: the endpoint accepting connections.
set /a ATTEMPTS=0
:wait
timeout /t 5 /nobreak >nul
set /a ATTEMPTS+=1
netstat -ano | findstr /R /C:":8080 .*LISTENING" >nul 2>&1
if not errorlevel 1 goto ready
if !ATTEMPTS! lss 96 (
    set /a SEC=!ATTEMPTS!*5
    echo    ... !SEC!s
    goto wait
)
echo.
echo WARNING: port 8080 did not come up in 8 minutes.
echo Check the "1 - JaCaMo" window. Going on anyway.

:ready
echo.
echo =========================================================
echo   jacamo-rest is up.
echo.
echo   DO NOT CLOSE ANY WINDOW.
echo.
echo   The JaCaMo window will stop printing after
echo   "Work order system ready" - that is NORMAL:
echo   it sits idle, waiting for the calls from MASPY.
echo =========================================================
rem The Jason agent only finishes setting up the organization AFTER the REST API
rem comes up; a ticket arriving before that would be lost.
timeout /t 20 /nobreak

echo.
echo [2/6] Opening JADE (provider, native HTTP-MTP with mutual TLS)...
start "2 - JADE" "%~dp0scripts\2_jade.bat"
timeout /t 6 /nobreak >nul

echo [3/6] Opening the MASPY coordinator...
start "3 - Coordinator" "%~dp0scripts\3_coordinator.bat"
timeout /t 6 /nobreak >nul

echo [4/6] Opening the SPADE field team...
start "5 - SPADE" "%~dp0scripts\5_spade.bat"
timeout /t 10 /nobreak >nul

echo [5/6] Opening the call input...
start "4 - Input" "%~dp0scripts\4_input.bat"
timeout /t 2 /nobreak >nul

echo [6/6] Opening the staff roster...
start "6 - Roster" "%~dp0scripts\6_roster.bat"

echo.
echo =========================================================
echo   All up. Type ONLY the text between quotes ^(without the quotes^),
echo   in the window given for each step:
echo.
echo   STEP 1  in WINDOW 4: "there is a branch touching the wiring in the square"
echo            DENIED: without a qualified electrician, the organization
echo            does not authorize the intervention.
echo            WAIT for the REPORT of INC-0001 in window 3.
echo.
echo   STEP 2  in WINDOW 6: "electrician"
echo            puts the QUALIFIED ELECTRICIAN ON SHIFT. With the electrician
echo            on shift, the organization becomes well-formed and JaCaMo
echo            authorizes INC-0001 on its own: nobody retypes the call.
echo            Rostering a team is a fact of the utility, not a decision
echo            of the coordinator: window 6 talks directly to the work
echo            order system, without going through MASPY.
echo            WAIT for "Well-formed group" in window 1.
echo.
echo   STEP 3+4  in WINDOW 4: "pair"
echo            sends the two calls in sequence. One of them ties up the
echo            in-house team (SPADE); the other arrives with the team
echo            busy, is refused, and the coordinator re-deliberates
echo            towards the auction in JADE. Which will be which depends
echo            on which Gemini call answers first.
echo.
echo            A single command because the 2nd call has to arrive
echo            DURING the execution of the 1st - typing by hand, that
echo            depended on your speed, and it failed three times.
echo.
echo            WAIT FOR BOTH REPORTS. The one that goes to JADE closes in
echo            seconds; the one that stays with the team takes ~60s.
echo            Closing before that loses the second report.
echo.
echo   (by hand, if you prefer: type the pole call, and the sparks
echo    one WHILE window 5 still shows "Executing")
echo =========================================================
echo.
echo Follow the "3 - Coordinator" window: the transparency log
echo shows INBOUND/OUTBOUND for every message, with the incident
echo key (INC-0001, INC-0002...) correlating everything.
echo.
echo When the demonstration is over, CLOSE the other 4 windows and
echo come back here: this window joins all the logs into a single file.
echo.
pause

echo.
echo Joining the logs...
set "FULL=%LOGS%\demo_full.txt"
(
  echo ############ ENVIRONMENT ############
  echo Date: %DATE% %TIME%
  java -version 2>&1
  python --version 2>&1
  echo.
  echo ############ MASPY COORDINATOR ############
  if exist "%LOGS%\demo_coordinator.txt" (type "%LOGS%\demo_coordinator.txt") else (echo ^(no log^))
  echo.
  echo ############ JaCaMo - WORK ORDER SYSTEM ############
  if exist "%LOGS%\demo_jacamo.txt" (type "%LOGS%\demo_jacamo.txt") else (echo ^(no log^))
  echo.
  echo ############ SPADE - FIELD TEAM ############
  if exist "%LOGS%\demo_spade.txt" (type "%LOGS%\demo_spade.txt") else (echo ^(no log^))
  echo.
  echo ############ JADE - PROVIDER ############
  if exist "%LOGS%\demo_jade.txt" (type "%LOGS%\demo_jade.txt") else (echo ^(no log^))
  echo.
  echo ############ BOUNDARY LOG ^(JSONL^) ############
  if exist "%BOUNDARY_LOG%" (type "%BOUNDARY_LOG%") else (echo ^(no log^))
) > "%FULL%" 2>&1

rem The same boundary log as a plain-text report, one entry per message: what came
rem in, what went into MASPY, what MASPY sent and where the boundary sent it.
set "REPORT=%LOGS%\boundary_report.txt"
python "%~dp0Maspy\boundary_report.py" "%BOUNDARY_LOG%" -o "%REPORT%"

echo.
echo =========================================================
echo   DONE. The full log is at:
echo   %FULL%
echo   The boundary report (for reading) is at:
echo   %REPORT%
echo =========================================================
start notepad "%FULL%"
if exist "%REPORT%" start notepad "%REPORT%"
pause
endlocal
