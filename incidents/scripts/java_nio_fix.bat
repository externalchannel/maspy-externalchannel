@echo off
rem java_nio_fix.bat -- called by the JaCaMo launchers before starting Gradle.
rem
rem On some Windows machines Java's Pipe.open() and Selector.open() fail with
rem "Unable to establish loopback connection". JDK 17 builds those internal pipes
rem on AF_UNIX sockets in the temp folder, and under the user profile that can
rem fail. Gradle and jacamo-rest (Jetty) depend on NIO and stop; JADE and the
rem Python side do not.
rem
rem Pointing jdk.net.unixdomain.tmpdir outside the profile fixes it. It is
rem harmless where the problem does not exist, and if the folder cannot be
rem created Java still works (checked with a folder that does not exist). A
rem JAVA_TOOL_OPTIONS already set by the user is left alone.
rem
rem No setlocal on purpose: the variable must reach the caller.
if defined JAVA_TOOL_OPTIONS goto :eof
set "UDS_DIR=%SystemDrive%\tmp\uds"
if not exist "%UDS_DIR%" mkdir "%UDS_DIR%" 2>nul
set "JAVA_TOOL_OPTIONS=-Djdk.net.unixdomain.tmpdir=%UDS_DIR%"
set "UDS_DIR="
