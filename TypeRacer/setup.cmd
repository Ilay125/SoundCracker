@echo off
rem One-time setup: creates .venv inside this folder and installs the backend's
rem dependencies into it. Nothing is installed system-wide.
rem Run it from a Command Prompt (cmd).
rem
rem     setup.cmd          what the server needs
rem     setup.cmd dev      also the test and analysis tools (pytest, Playwright, numpy, scipy)
rem
rem Needs Python 3.14 on PATH (python --version).

setlocal
set "ROOT=%~dp0"
set "PY=%ROOT%.venv\Scripts\python.exe"
set "REQ=requirements.txt"
if /i "%~1"=="dev" set "REQ=requirements-dev.txt"
if /i "%~1"=="-dev" set "REQ=requirements-dev.txt"

if not exist "%PY%" (
    echo Creating Python environment in "%ROOT%.venv"
    python -m venv "%ROOT%.venv"
    if errorlevel 1 (
        echo Could not create the environment. Is Python 3.14 installed and on PATH? 1>&2
        exit /b 1
    )
)
"%PY%" -m pip install --disable-pip-version-check --upgrade -r "%ROOT%backend\%REQ%"
if errorlevel 1 exit /b 1

"%PY%" --version
echo Done. Next: typeracer.cmd init-config   then   typeracer.cmd serve
exit /b 0
