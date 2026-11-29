@echo off
rem Keeps Caddy (the HTTPS front) running with deploy\Caddyfile.
rem Used by the scheduled task that install_tasks.cmd registers; can also be run by hand.
rem
rem Caddy must be installed and on PATH (for example: winget install CaddyServer.Caddy).

setlocal
set "HERE=%~dp0"
set "LOG=%HERE%caddy.log"
set "CADDYFILE=%HERE%..\Caddyfile"

where caddy >nul 2>&1
if errorlevel 1 goto nocaddy

:loop
>>"%LOG%" echo %DATE% %TIME% starting caddy
caddy run --config "%CADDYFILE%" --adapter caddyfile >>"%LOG%" 2>&1
>>"%LOG%" echo %DATE% %TIME% caddy exited with code %ERRORLEVEL%, restarting in 10 s
ping -n 11 127.0.0.1 >nul
goto loop

:nocaddy
>>"%LOG%" echo %DATE% %TIME% caddy is not on PATH, install it first
echo caddy is not on PATH. Install it first, for example: winget install CaddyServer.Caddy 1>&2
exit /b 1
