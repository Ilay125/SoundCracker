# Registers two scheduled tasks that start at boot and keep running:
#     "TypeRacer Backend"   -> start_backend.ps1
#     "TypeRacer Caddy"     -> start_caddy.ps1
# and opens Windows Firewall for inbound 80 and 443 (Caddy). Port 8000 is NOT opened.
#
# Run once, from an elevated PowerShell ("Run as administrator"), on the always-on computer:
#     .\deploy\windows\install_tasks.ps1
# Remove everything again with:
#     .\deploy\windows\install_tasks.ps1 -Uninstall
#
# The tasks run as the current user without storing a password (S4U logon),
# whether or not that user is signed in.

param([switch]$Uninstall)

$ErrorActionPreference = "Stop"
$tasks = @{
    "TypeRacer Backend" = Join-Path $PSScriptRoot "start_backend.ps1"
    "TypeRacer Caddy"   = Join-Path $PSScriptRoot "start_caddy.ps1"
}
$firewallRule = "TypeRacer HTTPS (Caddy 80, 443)"

$identity = [Security.Principal.WindowsIdentity]::GetCurrent()
$isAdmin = (New-Object Security.Principal.WindowsPrincipal $identity).IsInRole(
    [Security.Principal.WindowsBuiltInRole]::Administrator)
if (-not $isAdmin) {
    Write-Error "Run this script from an elevated PowerShell (Run as administrator)."
    exit 1
}

if ($Uninstall) {
    foreach ($name in $tasks.Keys) {
        if (Get-ScheduledTask -TaskName $name -ErrorAction SilentlyContinue) {
            Stop-ScheduledTask -TaskName $name -ErrorAction SilentlyContinue
            Unregister-ScheduledTask -TaskName $name -Confirm:$false
            Write-Host "Removed task '$name'"
        }
    }
    Get-NetFirewallRule -DisplayName $firewallRule -ErrorAction SilentlyContinue | Remove-NetFirewallRule
    Write-Host "Removed firewall rule (if it existed). Data and configuration were not touched."
    exit 0
}

$principal = New-ScheduledTaskPrincipal -UserId $identity.Name -LogonType S4U -RunLevel Limited
$trigger = New-ScheduledTaskTrigger -AtStartup
$settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries `
    -StartWhenAvailable -RestartCount 3 -RestartInterval (New-TimeSpan -Minutes 1) `
    -ExecutionTimeLimit ([TimeSpan]::Zero) -MultipleInstances IgnoreNew

foreach ($name in $tasks.Keys) {
    $script = $tasks[$name]
    $action = New-ScheduledTaskAction -Execute "powershell.exe" `
        -Argument "-NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File `"$script`""
    Register-ScheduledTask -TaskName $name -Action $action -Trigger $trigger -Principal $principal `
        -Settings $settings -Force | Out-Null
    Start-ScheduledTask -TaskName $name
    Write-Host "Registered and started task '$name'"
}

if (-not (Get-NetFirewallRule -DisplayName $firewallRule -ErrorAction SilentlyContinue)) {
    New-NetFirewallRule -DisplayName $firewallRule -Direction Inbound -Action Allow `
        -Protocol TCP -LocalPort 80, 443 | Out-Null
    Write-Host "Opened Windows Firewall for inbound TCP 80 and 443"
}

Write-Host ""
Write-Host "Check:  Get-ScheduledTask -TaskName 'TypeRacer*' | Get-ScheduledTaskInfo"
Write-Host "Then open https://<your domain>/api/health from another network."
