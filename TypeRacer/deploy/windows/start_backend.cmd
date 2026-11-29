@echo off
rem Keeps the TypeRacer backend running: starts it and restarts it if it exits.
rem Used by the scheduled task that install_tasks.cmd registers; can also be run by hand.
rem
rem The backend's own log is <data_dir>\logs\backend.log. This wrapper writes its start and
rem restart lines, and anything the backend prints, to deploy\windows\service.log.

setlocal
set "HERE=%~dp0"
set "LOG=%HERE%service.log"

:loop
>>"%LOG%" echo %DATE% %TIME% starting backend
call "%HERE%..\..\typeracer.cmd" serve >>"%LOG%" 2>&1
>>"%LOG%" echo %DATE% %TIME% backend exited with code %ERRORLEVEL%, restarting in 5 s
rem ping is used as the delay because "timeout" does not work without a console
ping -n 6 127.0.0.1 >nul
goto loop
