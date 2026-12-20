@echo off
rem Restarts the backend, for example after updating the code.
rem (Changing an invite code does NOT need this: the running server picks that up by itself.)
rem
rem Works both ways the backend can be running:
rem   * as the "TypeRacer Backend" scheduled task (installed with install_tasks.cmd):
rem     the task is stopped and started again. Run this from an administrator Command Prompt.
rem   * started by hand with "typeracer serve": the old one is stopped and a new one
rem     is started in a new window.
rem
rem If you changed the port in config\server.toml, change 8000 below as well.

setlocal
set "HERE=%~dp0"
set "PORT=8000"
set "TASK=TypeRacer Backend"

set "HAS_TASK=1"
schtasks /Query /TN "%TASK%" >nul 2>&1
if errorlevel 1 set "HAS_TASK=0"

if "%HAS_TASK%"=="1" schtasks /End /TN "%TASK%" >nul 2>&1

rem The backend's Python process can outlive whatever started it, so stop whatever
rem still listens on the port.
set "STOPPED=0"
for /f "tokens=5" %%p in ('netstat -ano ^| findstr /r /c:":%PORT% .*LISTENING"') do (
    taskkill /PID %%p /F >nul 2>&1
    set "STOPPED=1"
)
if "%STOPPED%"=="1" echo Stopped the backend that was running on port %PORT%.
if "%STOPPED%"=="0" echo Nothing was running on port %PORT%.
ping -n 2 127.0.0.1 >nul

if "%HAS_TASK%"=="1" goto viatask

echo Starting the backend in a new window. Close that window, or press Ctrl+C in it, to stop it.
start "TypeRacer backend" cmd /k call "%HERE%..\..\typeracer.cmd" serve
exit /b 0

:viatask
schtasks /Run /TN "%TASK%" >nul 2>&1
if errorlevel 1 goto taskfailed
echo Started the "%TASK%" scheduled task again.
exit /b 0

:taskfailed
echo Could not start the "%TASK%" scheduled task. 1>&2
echo Open the Command Prompt with "Run as administrator" and run this again. 1>&2
exit /b 1
