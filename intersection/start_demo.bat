@echo off
rem ===========================================================================
rem  start_demo.bat  --  intersection: WATCH the two MASPY systems
rem ===========================================================================
rem  What gives the VERDICT is validate.py, and it silences the three processes on
rem  opposite -- one window per process, so that the boundary can be SEEN at
rem  work: [INBOUND ], [OUTBOUND], [DELIVERY] and the [DISCARD ] of the forged
rem  message.
rem
rem The commands exist without it. They are three long lines, each with a port, a
rem secret and the list of the six vehicles; typing that in front of the
rem committee, in the right order, is the risk this file removes.
rem
rem  It does NOT replace validate.py: watching six vehicles cross is not the same
rem  as checking that no conflicting pair crossed together.
rem ===========================================================================
setlocal enabledelayedexpansion
cd /d "%~dp0"

rem --- the scenario, in a single place ----------------------------------------
rem The same values as validate.py. If one changes there, it changes here.
set "CONTROL_PORT=9700"
set "FLEET_PORT=9710"
set "INTRUDER_PORT=9720"
set "SECRET=fleet-control-secret"
set "VEHICLES=vehicle_1,vehicle_2,vehicle_3,vehicle_4,vehicle_5,vehicle_6"
rem Interleaved axes -- NS, EW, NS... -- so that there is real contention at the
rem intersection. Arrivals all on the same axis would never force a phase change.
set "PLAN=vehicle:NS,vehicle:EW,vehicle:NS,vehicle:EW,vehicle:NS,vehicle:EW"

rem Re-entry: each child window is THIS file, called with --window.
rem One file instead of four (C1 uses scripts\N_*.bat) because here the three
rem command lines all come out of the constants above -- splitting them into files
rem of their own would scatter port and secret over four places that would have
rem to agree with each other.
if /i "%~1"=="--window" goto window

echo ===========================================================================
echo   intersection -- two MASPY systems cooperating across the boundary
echo ===========================================================================
echo.
echo   An intersection. Six vehicles ask the traffic light for passage stating
echo   their axis; the traffic light lets through whoever is on green and holds
echo   the rest. The two systems share no process, Admin, memory nor file: they
echo   only talk through the ExternalChannel -- the SAME file as C1, imported.
echo.
echo   3 windows will open:
echo     traffic light  system 'control', port %CONTROL_PORT%
echo     fleet          system 'fleet', 6 vehicles, port %FLEET_PORT%
echo     intruder       FAKE traffic light, without the secret, port %INTRUDER_PORT%
echo.
echo   It takes about 30 seconds. It uses no Java, JaCaMo, SPADE, JADE nor Gemini.
echo.
pause

rem --- the channel comes from the neighbouring folder --------------------------
rem Failing here, before opening any window, is better than three windows each
rem dying with its own half of the message.
if not exist "%~dp0..\incidents\Maspy\external_channel.py" (
    echo.
    echo ERROR: the ExternalChannel was not found at:
    echo     %~dp0..\incidents\Maspy\external_channel.py
    echo.
    echo intersection has NO copy of the channel: it uses the one in incidents, which
    echo must sit next to this folder, in the same parent folder.
    echo.
    pause
    exit /b 1
)

rem --- free ports -------------------------------------------------------------
rem A leftover from a previous run matters more here than in C1: control.py has no
rem natural end, it runs until stopped. A traffic light forgotten from yesterday
rem would answer today's vehicles, with the previous round's phase and queues --
rem and the demonstration would merely look "odd", not broken.
set "BUSY="
netstat -ano | findstr /R /C:":%CONTROL_PORT% .*LISTENING" >nul 2>&1
if not errorlevel 1 set "BUSY=%CONTROL_PORT% traffic-light"
netstat -ano | findstr /R /C:":%FLEET_PORT% .*LISTENING" >nul 2>&1
if not errorlevel 1 set "BUSY=!BUSY! %FLEET_PORT% fleet"
netstat -ano | findstr /R /C:":%INTRUDER_PORT% .*LISTENING" >nul 2>&1
if not errorlevel 1 set "BUSY=!BUSY! %INTRUDER_PORT% intruder"
if not "!BUSY!"=="" (
    echo.
    echo ERROR: something is already listening on: !BUSY!
    echo.
    echo A process was left over from a previous run. Close the open windows and
    echo run this again. To find the PID:
    echo     netstat -ano ^| findstr ":%CONTROL_PORT% :%FLEET_PORT% :%INTRUDER_PORT%"
    echo and then: taskkill /PID ^<pid^> /F
    echo.
    pause
    exit /b 1
)

rem --- one log folder per run -------------------------------------------------
rem A fixed name would collide with a still-open window from the previous run: the
rem file would be locked and the capture would die before it started.
for /f %%i in ('powershell -NoProfile -Command "Get-Date -Format yyyyMMdd_HHmmss"') do set "STAMP=%%i"
set "LOGS=%~dp0logs\demo_%STAMP%"
rem Detailed level in the three windows: the logs keep each payload exactly as it
rem arrived and as it left, which is what boundary_report.txt shows.
set "BOUNDARY_LOG_LEVEL=detailed"
if not exist "%~dp0logs" mkdir "%~dp0logs"
mkdir "%LOGS%"
echo.
echo Logs of this run: %LOGS%
echo.

rem The log folder goes through an ENVIRONMENT VARIABLE, and not as an argument.
rem   'C:\Users\Jane' is not recognized as an internal command...
rem
rem START opens a .bat through `cmd /c`, and `cmd /c` has the rule described in
rem `cmd /?`: it only preserves the quotes when there are EXACTLY TWO on the line;
rem if there are more, it strips the first and the last and runs the rest. With
rem the log folder passed in quotes there were four, so
rem   "C:\...\start_demo.bat" --window control "C:\...\logs\demo_x"
rem became
rem   C:\...\start_demo.bat" --window control "C:\...\logs\demo_x
rem and cmd tried to run 'C:\Users\Jane' -- the path up to the 1st space.
rem
rem With only two quotes, around the file itself, the rule preserves them. That is
rem why no argument here may contain a space: '--window control' does not.
echo [1/3] Opening the traffic light...
start "traffic light" "%~f0" --window control

rem The fleet waits 3s before the first request; if the traffic light is not
rem listening yet, those requests are lost and some vehicle never crosses.
rem Probing the port is more reliable than timing MASPY's start-up.
echo       waiting for port %CONTROL_PORT% to open...
set /a ATTEMPTS=0
:wait_control
rem A 1s wait. It is not `timeout`: it REFUSES to run with redirected input --
rem 'input redirection is not supported' --, and whoever ran this launcher from
rem inside a script would see dozens of those lines and, worse, every wait turned
rem instantaneous: the fleet would ask for passage before the traffic light
rem existed. `ping` on loopback has no such restriction.
ping -n 2 127.0.0.1 >nul
set /a ATTEMPTS+=1
netstat -ano | findstr /R /C:":%CONTROL_PORT% .*LISTENING" >nul 2>&1
if not errorlevel 1 goto control_up
if !ATTEMPTS! lss 30 goto wait_control
echo       WARNING: the port did not come up in 30s. Check the traffic light window.
echo                Going on anyway.
:control_up

echo [2/3] Opening the fleet, with the six vehicles...
start "fleet" "%~f0" --window fleet

rem No pause between the two: the intruder waits 4s on its own, to forge while
rem there is still a vehicle stopped at red. Delaying it here would make the
rem refusal happen with the intersection already empty -- it would pass, and
rem prove nothing.
echo [3/3] Opening the intruder...
start "intruder" "%~f0" --window intruder

echo.
echo ===========================================================================
echo   WHAT TO LOOK AT, while it runs
echo ===========================================================================
echo.
echo   traffic light WINDOW  [INBOUND ] vehicle_N@fleet -^> /request ... verified
echo                         [OUTBOUND] traffic_light_1@control -^> vehicle_N
echo                         whoever asks is told apart by name, one by one.
echo.
echo   fleet WINDOW          [INBOUND ] traffic_light_1@control -^> /passage/vehicle_N
echo                         [DELIVERY] -^> vehicle_N
echo                         the answer reaches the RIGHT vehicle inside the system.
echo.
echo                         [DISCARD ] ... invalid_signature
echo                         that is the intruder's message. It claims to be
echo                         'control', with the same name as the real traffic
echo                         light, and does not get through: it lacks the secret.
echo.
echo   intruder WINDOW       only [OUTBOUND]. It sends, and nothing happens.
echo.
echo   The word 'verified' at the end of each [INBOUND ] is the provenance: the
echo   sender is registered and the signature matches.
echo.
echo ===========================================================================

rem The fleet ends by itself and writes res_fleet.json at the end -- that is the
rem sign the round is over. The traffic light does not end: it stays up waiting.
set /a T=0
:wait_end
rem A 2s wait -- `ping` for the same reason as the previous wait.
ping -n 3 127.0.0.1 >nul
set /a T+=2
if exist "%LOGS%\res_fleet.json" goto round_over
if !T! lss 120 goto wait_end
echo.
echo WARNING: the fleet did not finish in 2 minutes. Check the 'fleet' window.
goto after_round

:round_over
echo.
echo   The fleet finished: every vehicle completed, or its time limit ran out.

:after_round
echo.
echo   When you are done looking at the windows, come back here and press a key:
echo   I will stop the traffic light and join the logs into a single file.
echo.
pause

rem The traffic light does not stop by itself. Leaving it alive makes the next run
rem abort at the port check -- or, worse, if that check is done some other way,
rem makes tomorrow's vehicles talk to today's traffic light.
echo.
echo Stopping the traffic light on port %CONTROL_PORT%...
for /f "tokens=5" %%p in ('netstat -ano ^| findstr /R /C:":%CONTROL_PORT% .*LISTENING"') do taskkill /PID %%p /F >nul 2>&1

echo Joining the logs...
rem The windows' logs are UTF-8; without this, 'type' would rewrite them in cp850.
chcp 65001 >nul
set "FULL=%LOGS%\demo_full.txt"
(
  echo ############ ENVIRONMENT ############
  echo Date: %DATE% %TIME%
  python --version 2>&1
  echo.
  echo ############ CHANNEL PROVENANCE ############
  echo Where the ExternalChannel that just ran came from: path, sha256 and the
  echo incidents commit. It is the evidence that there is no local copy.
  python -c "import json,shared_channel as c; print(json.dumps(c.provenance(), indent=2))" 2>&1
  echo.
  echo ############ BOUNDARY LOG - CONTROL ############
  if exist "%LOGS%\log_control.jsonl" (type "%LOGS%\log_control.jsonl") else (echo ^(no log^))
  echo.
  echo ############ BOUNDARY LOG - FLEET ############
  if exist "%LOGS%\log_fleet.jsonl" (type "%LOGS%\log_fleet.jsonl") else (echo ^(no log^))
  echo.
  echo ############ BOUNDARY LOG - INTRUDER ############
  if exist "%LOGS%\log_intruder.jsonl" (type "%LOGS%\log_intruder.jsonl") else (echo ^(no log^))
  echo.
  echo ############ CROSSINGS - res_fleet.json ############
  if exist "%LOGS%\res_fleet.json" (type "%LOGS%\res_fleet.json") else (echo ^(no result^))
  echo.
  echo ############ TRAFFIC LIGHT DIARY - res_control.json ############
  if exist "%LOGS%\res_control.json" (type "%LOGS%\res_control.json") else (echo ^(no diary^))
) > "%FULL%" 2>&1

rem Without res_fleet.json there was no crossing at all, and the joined file comes
rem out with '(no log)' in every section -- full of headers and empty of evidence.
rem Announcing 'DONE' in that case would be the worst possible outcome in front of
rem the committee.
if not exist "%LOGS%\res_fleet.json" (
    echo.
    echo =========================================================================
    echo   ATTENTION: this run produced NO evidence.
    echo.
    echo   No vehicle completed the crossing. The joined file exists, but it is
    echo   empty of content. Before repeating, check in the three windows which
    echo   one did not come up, and confirm that the ports were free.
    echo =========================================================================
)
rem The three boundary logs merged into one plain-text report, in time order: a
rem message leaves one system as OUT and arrives at the other as IN. The report
rem script lives in incidents; shared_channel is what knows where.
set "REPORT=%LOGS%\boundary_report.txt"
python -c "import sys, shared_channel, boundary_report as b; b.write_report(sys.argv[1:4], sys.argv[4])" "%LOGS%\log_control.jsonl" "%LOGS%\log_fleet.jsonl" "%LOGS%\log_intruder.jsonl" "%REPORT%"

echo.
echo ===========================================================================
echo   DONE. Full log at:
echo   %FULL%
echo   The boundary report (for reading) is at:
echo   %REPORT%
echo.
echo   This was a DEMONSTRATION, not a verification. Watching the six vehicles
echo   cross does not prove that no pair of conflicting axes crossed together:
echo   what checks that is validate.py, which measures the time window of each
echo   crossing and looks for overlaps.
echo.
echo       python validate.py
echo.
echo   Run it with these windows CLOSED: it starts its own three processes, on
echo   the same ports.
echo ===========================================================================
start notepad "%FULL%"
if exist "%REPORT%" start notepad "%REPORT%"
pause
endlocal
exit /b 0

rem ===========================================================================
rem  ONE WINDOW, ONE PROCESS
rem ===========================================================================
:window
rem  %2 = which process. The log folder comes in an environment variable,
rem  inherited from the parent window -- see the note on START's quotes, above.
set "WHO=%~2"
if "%LOGS%"=="" echo ERROR: LOGS is empty -- this window is opened by start_demo.bat, not by hand. & pause & exit /b 1

rem -u: on the console Python would already be line by line, but it only takes
rem someone redirecting this window for it to start buffering in blocks and stay
rem mute until the end -- the defect this launcher exists not to have.
set PYTHONIOENCODING=utf-8
rem Python emits UTF-8; without aligning the code page, the console decodes with
rem cp850 and accented text comes out garbled.
chcp 65001 >nul

if /i "%WHO%"=="control" title traffic light - system 'control', port %CONTROL_PORT%
if /i "%WHO%"=="control" set "LINE=control.py %CONTROL_PORT% %FLEET_PORT% %SECRET% "%LOGS%" %VEHICLES%"

if /i "%WHO%"=="fleet" title fleet - system 'fleet', 6 vehicles, port %FLEET_PORT%
if /i "%WHO%"=="fleet" set "LINE=fleet.py %FLEET_PORT% %CONTROL_PORT% %SECRET% "%LOGS%" %PLAN%"

if /i "%WHO%"=="intruder" title intruder - FAKE traffic light, port %INTRUDER_PORT%
if /i "%WHO%"=="intruder" set "LINE=intruder.py %INTRUDER_PORT% %FLEET_PORT% "%LOGS%" %VEHICLES%"

if "!LINE!"=="" echo ERROR: unknown window: %WHO% & pause & exit /b 1

rem No pipe, and no capturing the output into a file -- unlike the C1 scripts, and
rem on purpose. Two reasons:
rem
rem Here the window's output is a DUPLICATE. Everything that shows on screen comes
rem from the boundary log, which the channel itself already writes in UTF-8, line by
rem line, to the log_*.jsonl files -- which are, by the way, what validate.py reads.
rem In C1 it is not so: there the window narrates the deliberation, which does not
rem exist anywhere else, and so it is worth capturing.
rem
rem And any intermediary costs liveness. Swapped for a StreamWriter, the file kept
rem up, but the SCREEN started lagging behind the file. In a window whose only job
rem is to be watched, that is the wrong cost.
python -u !LINE!
echo.
echo [finished - press a key to close this window]
pause >nul
exit /b 0
