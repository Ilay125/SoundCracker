@echo off
rem Opens the offline round viewer in your default browser (Chrome or Edge).
rem No server and no internet are involved: the page reads the folder you pick.
rem Run it from a Command Prompt (cmd), or double-click it.

set "VIEWER=%~dp0tools\viewer\viewer.html"
if not exist "%VIEWER%" (
    echo The viewer page is missing: "%VIEWER%" 1>&2
    exit /b 1
)
start "" "%VIEWER%"
