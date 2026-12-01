@echo off
title 2 - JADE (provider, native HTTP-MTP)
cd /d "%~dp0..\Jade"

if "%LOGS%"=="" set "LOGS=%~dp0..\logs"
if not exist "%LOGS%" mkdir "%LOGS%"

python "%~dp0..\security\setup_mtp_tls.py" >nul
if errorlevel 1 (
    echo ERROR: security\setup_mtp_tls.py failed: the TLS identities are not in place.
    pause
    exit /b 1
)
java --add-opens java.xml/com.sun.org.apache.xerces.internal.jaxp=ALL-UNNAMED -cp "bin;lib/jade-4.3.jar" jade.Boot -conf "%USERPROFILE%\.maspy\secrets\jade_mtp_https.properties" -name jade -local-host 127.0.0.1 -local-port 1099 -jade_imtp_leap_JICP_JICPServer_acceptlocalhostonly true -mtp "jade.mtp.http.MessageTransportProtocol(https://127.0.0.1:7778/acc)" "provider:power_grid.IncidentProvider" 2>&1 | powershell -NoProfile -Command "$input | Tee-Object -FilePath '%LOGS%\demo_jade.txt'"
echo.
echo [finished - press a key to close]
pause >nul
