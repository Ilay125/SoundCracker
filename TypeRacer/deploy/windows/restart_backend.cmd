@echo off
rem Restarts the backend after a configuration or code change.
rem Run from a Command Prompt opened with "Run as administrator".
rem
rem Stops the scheduled task, ends whatever still listens on 127.0.0.1:8000
rem (the backend's Python process can outlive the task wrapper), then starts the task again.
rem If you changed the port in config\server.toml, change 8000 below as well.

setlocal
schtasks /End /TN "TypeRacer Backend" >nul 2>&1
for /f "tokens=5" %%p in ('netstat -ano ^| findstr /r /c:"127\.0\.0\.1:8000 .*LISTENING"') do (
    echo Stopping process %%p on port 8000
    taskkill /PID %%p /F >nul 2>&1
)
schtasks /Run /TN "TypeRacer Backend"
