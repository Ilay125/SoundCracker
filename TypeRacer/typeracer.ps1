# Runs the operator command line with the project's Python environment.
# Works from any folder:
#     .\typeracer.ps1 init-config
#     .\typeracer.ps1 serve
#     .\typeracer.ps1 list
#     .\typeracer.ps1 coverage --by-hardware
#     .\typeracer.ps1 export --zip
#     .\typeracer.ps1 delete --participant P-XXXXXXXXXX
# Run  .\typeracer.ps1 --help  for everything.

$root = $PSScriptRoot
$python = Join-Path $root ".venv\Scripts\python.exe"
if (-not (Test-Path $python)) {
    Write-Error "No Python environment at $python. Run .\setup.ps1 first."
    exit 1
}
$previous = $env:PYTHONPATH
$env:PYTHONPATH = Join-Path $root "backend"
try {
    & $python -m typeracer_backend @args
    $code = $LASTEXITCODE
} finally {
    $env:PYTHONPATH = $previous
}
exit $code
