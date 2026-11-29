@echo off
rem Runs the operator command line with the project's Python environment.
rem Run it from a Command Prompt (cmd), from any folder:
rem     typeracer.cmd init-config
rem     typeracer.cmd serve
rem     typeracer.cmd list
rem     typeracer.cmd coverage --by-hardware
rem     typeracer.cmd export --zip
rem     typeracer.cmd delete --participant P-XXXXXXXXXX
rem Run  typeracer.cmd --help  for everything.

setlocal
set "ROOT=%~dp0"
set "PY=%ROOT%.venv\Scripts\python.exe"
if not exist "%PY%" (
    echo No Python environment at "%ROOT%.venv". Run setup.cmd first, or see "Quick installation" in README.md. 1>&2
    exit /b 1
)
set "PYTHONPATH=%ROOT%backend"
"%PY%" -m typeracer_backend %*
exit /b %ERRORLEVEL%
