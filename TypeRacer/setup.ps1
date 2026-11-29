# One-time setup: creates .venv inside this folder and installs the backend's
# dependencies into it. Nothing is installed system-wide.
#
#     .\setup.ps1          # what the server needs
#     .\setup.ps1 -Dev     # also the test and analysis tools (pytest, Playwright, numpy, scipy)
#
# Needs Python 3.14 on PATH (python --version).

param([switch]$Dev)

$ErrorActionPreference = "Stop"
$root = $PSScriptRoot
$venv = Join-Path $root ".venv"
$python = Join-Path $venv "Scripts\python.exe"

if (-not (Test-Path $python)) {
    Write-Host "Creating Python environment in $venv"
    python -m venv $venv
}
$requirements = if ($Dev) { "requirements-dev.txt" } else { "requirements.txt" }
& $python -m pip install --disable-pip-version-check --upgrade -r (Join-Path $root "backend\$requirements")
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

& $python --version
Write-Host "Done. Next: .\typeracer.ps1 init-config   then   .\typeracer.ps1 serve"
