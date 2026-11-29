# Keeps Caddy (the HTTPS front) running with deploy\Caddyfile.
# Used by the scheduled task that install_tasks.ps1 registers; can also be run by hand.
#
# Caddy must be installed and on PATH (for example: winget install CaddyServer.Caddy).

$root = Resolve-Path (Join-Path $PSScriptRoot "..\..")
$caddyfile = Join-Path $root "deploy\Caddyfile"
$log = Join-Path $PSScriptRoot "caddy.log"

$caddy = Get-Command caddy -ErrorAction SilentlyContinue
if (-not $caddy) {
    Add-Content -Path $log -Value "$(Get-Date -Format s) caddy is not on PATH; install it first"
    exit 1
}

while ($true) {
    Add-Content -Path $log -Value "$(Get-Date -Format s) starting caddy"
    & $caddy.Source run --config $caddyfile --adapter caddyfile *>> $log
    Add-Content -Path $log -Value "$(Get-Date -Format s) caddy exited with code $LASTEXITCODE; restarting in 10 s"
    Start-Sleep -Seconds 10
}
