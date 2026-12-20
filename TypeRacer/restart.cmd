@echo off
rem Restarts the backend. Short name for deploy\windows\restart_backend.cmd; see that file.
rem Run it from a Command Prompt (cmd) in the TypeRacer folder:   restart
call "%~dp0deploy\windows\restart_backend.cmd" %*
