@echo off
rem Registers two scheduled tasks that start at boot and keep running:
rem     "TypeRacer Backend"   -> start_backend.cmd
rem     "TypeRacer Caddy"     -> start_caddy.cmd
rem and opens Windows Firewall for inbound TCP 80 and 443 (Caddy). Port 8000 is NOT opened.
rem
rem Run once on the always-on computer, from a Command Prompt opened with
rem "Run as administrator":
rem     deploy\windows\install_tasks.cmd
rem Remove everything again with:
rem     deploy\windows\install_tasks.cmd uninstall
rem Only write the two task definitions to %TEMP% and change nothing (no administrator needed):
rem     deploy\windows\install_tasks.cmd check
rem
rem The tasks run as the current user without storing a password (S4U logon), whether or
rem not that user is signed in, and have no time limit.

setlocal EnableExtensions
set "HERE=%~dp0"
set "RULE=TypeRacer HTTPS - Caddy 80 and 443"
set "MODE=install"
if /i "%~1"=="uninstall" set "MODE=uninstall"
if /i "%~1"=="check" set "MODE=check"

if "%MODE%"=="check" goto check

net session >nul 2>&1
if errorlevel 1 goto notadmin
if "%MODE%"=="uninstall" goto uninstall

call :register "TypeRacer Backend" "%HERE%start_backend.cmd"
if errorlevel 1 exit /b 1
call :register "TypeRacer Caddy" "%HERE%start_caddy.cmd"
if errorlevel 1 exit /b 1

netsh advfirewall firewall show rule name="%RULE%" >nul 2>&1
if not errorlevel 1 goto done
netsh advfirewall firewall add rule name="%RULE%" dir=in action=allow protocol=TCP localport=80,443 >nul
if errorlevel 1 goto firewallfailed
echo Opened Windows Firewall for inbound TCP 80 and 443

:done
echo.
echo Check:  schtasks /Query /TN "TypeRacer Backend"   and   schtasks /Query /TN "TypeRacer Caddy"
echo Then open https://your-domain/api/health from another network.
exit /b 0

:uninstall
schtasks /End /TN "TypeRacer Backend" >nul 2>&1
schtasks /Delete /TN "TypeRacer Backend" /F >nul 2>&1
schtasks /End /TN "TypeRacer Caddy" >nul 2>&1
schtasks /Delete /TN "TypeRacer Caddy" /F >nul 2>&1
netsh advfirewall firewall delete rule name="%RULE%" >nul 2>&1
echo Removed the two tasks and the firewall rule, where they existed.
echo Data and configuration were not touched.
echo If the backend still answers on port 8000, end its python.exe: see restart_backend.cmd.
exit /b 0

:check
call :write_xml "%TEMP%\typeracer-backend-task.xml" "%HERE%start_backend.cmd" "Keeps the TypeRacer backend running"
call :write_xml "%TEMP%\typeracer-caddy-task.xml" "%HERE%start_caddy.cmd" "Keeps Caddy running for TypeRacer"
echo Wrote the task definitions, nothing was registered:
echo   %TEMP%\typeracer-backend-task.xml
echo   %TEMP%\typeracer-caddy-task.xml
exit /b 0

:notadmin
echo Run this from a Command Prompt opened with "Run as administrator". 1>&2
exit /b 1

:firewallfailed
echo The tasks are registered, but the firewall rule could not be added. 1>&2
exit /b 1

rem ---------------------------------------------------------------------------
rem :register "task name" "script path"
:register
set "TASKNAME=%~1"
set "XML=%TEMP%\typeracer-task-%RANDOM%.xml"
call :write_xml "%XML%" "%~2" "TypeRacer dataset collection: %~nx2"
schtasks /Create /TN "%TASKNAME%" /XML "%XML%" /F
if errorlevel 1 goto registerfailed
del "%XML%" >nul 2>&1
schtasks /Run /TN "%TASKNAME%" >nul
echo Registered and started task "%TASKNAME%"
exit /b 0

:registerfailed
del "%XML%" >nul 2>&1
echo Could not register task "%TASKNAME%". 1>&2
exit /b 1

rem ---------------------------------------------------------------------------
rem :write_xml "output file" "script path" "description"
rem A boot-triggered task, current user, S4U logon, no execution time limit.
:write_xml
set "OUT=%~1"
set "SCRIPT=%~2"
set "DESC=%~3"
> "%OUT%" echo ^<?xml version="1.0"?^>
>>"%OUT%" echo ^<Task version="1.2" xmlns="http://schemas.microsoft.com/windows/2004/02/mit/task"^>
>>"%OUT%" echo   ^<RegistrationInfo^>
>>"%OUT%" echo     ^<Description^>%DESC%^</Description^>
>>"%OUT%" echo   ^</RegistrationInfo^>
>>"%OUT%" echo   ^<Triggers^>
>>"%OUT%" echo     ^<BootTrigger^>
>>"%OUT%" echo       ^<Enabled^>true^</Enabled^>
>>"%OUT%" echo     ^</BootTrigger^>
>>"%OUT%" echo   ^</Triggers^>
>>"%OUT%" echo   ^<Principals^>
>>"%OUT%" echo     ^<Principal id="Author"^>
>>"%OUT%" echo       ^<UserId^>%USERDOMAIN%\%USERNAME%^</UserId^>
>>"%OUT%" echo       ^<LogonType^>S4U^</LogonType^>
>>"%OUT%" echo       ^<RunLevel^>LeastPrivilege^</RunLevel^>
>>"%OUT%" echo     ^</Principal^>
>>"%OUT%" echo   ^</Principals^>
>>"%OUT%" echo   ^<Settings^>
>>"%OUT%" echo     ^<MultipleInstancesPolicy^>IgnoreNew^</MultipleInstancesPolicy^>
>>"%OUT%" echo     ^<DisallowStartIfOnBatteries^>false^</DisallowStartIfOnBatteries^>
>>"%OUT%" echo     ^<StopIfGoingOnBatteries^>false^</StopIfGoingOnBatteries^>
>>"%OUT%" echo     ^<AllowHardTerminate^>true^</AllowHardTerminate^>
>>"%OUT%" echo     ^<StartWhenAvailable^>true^</StartWhenAvailable^>
>>"%OUT%" echo     ^<AllowStartOnDemand^>true^</AllowStartOnDemand^>
>>"%OUT%" echo     ^<Enabled^>true^</Enabled^>
>>"%OUT%" echo     ^<ExecutionTimeLimit^>PT0S^</ExecutionTimeLimit^>
>>"%OUT%" echo     ^<RestartOnFailure^>
>>"%OUT%" echo       ^<Interval^>PT1M^</Interval^>
>>"%OUT%" echo       ^<Count^>3^</Count^>
>>"%OUT%" echo     ^</RestartOnFailure^>
>>"%OUT%" echo   ^</Settings^>
>>"%OUT%" echo   ^<Actions Context="Author"^>
>>"%OUT%" echo     ^<Exec^>
>>"%OUT%" echo       ^<Command^>cmd.exe^</Command^>
>>"%OUT%" echo       ^<Arguments^>/c "%SCRIPT%"^</Arguments^>
>>"%OUT%" echo     ^</Exec^>
>>"%OUT%" echo   ^</Actions^>
>>"%OUT%" echo ^</Task^>
exit /b 0
