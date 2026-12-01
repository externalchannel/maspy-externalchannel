@echo off
title 4 - Call input
cd /d "%~dp0..\Maspy"
rem Forcing UTF-8 removes the whole class.
set PYTHONIOENCODING=utf-8
rem Python emits UTF-8 (above); without aligning the code page, the console and
rem PowerShell decode with cp850 and accented text coming from outside (Gemini's
rem answer, for example) comes out garbled. This aligns both ends.
chcp 65001 >nul
python terminal_input.py
