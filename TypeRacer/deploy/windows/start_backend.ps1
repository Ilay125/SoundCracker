# Keeps the TypeRacer backend running: starts it and restarts it if it exits.
# Used by the scheduled task that install_tasks.ps1 registers; can also be run by hand.
#
# The backend's own log is <data_dir>\logs\backend.log. This wrapper writes its
# start and restart lines, and anything the backend prints, to deploy\windows\service.log.

$root = Resolve-Path (Join-Path $PSScriptRoot "..\..")
$log = Join-Path $PSScriptRoot "service.log"
$launcher = Join-Path $root "typeracer.ps1"

while ($true) {
    Add-Content -Path $log -Value "$(Get-Date -Format s) starting backend"
    & powershell.exe -NoProfile -ExecutionPolicy Bypass -File $launcher serve *>> $log
    Add-Content -Path $log -Value "$(Get-Date -Format s) backend exited with code $LASTEXITCODE; restarting in 5 s"
    Start-Sleep -Seconds 5
}
