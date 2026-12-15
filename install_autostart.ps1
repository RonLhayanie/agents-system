# Starts the agents system automatically when you log in to Windows, and keeps it running.
#   Install:  powershell -ExecutionPolicy Bypass -File install_autostart.ps1
#   Remove:   powershell -ExecutionPolicy Bypass -File install_autostart.ps1 -Remove
#
# It registers a scheduled task named "AgentsServer" that runs supervisor.py (no window) at logon.
# supervisor.py starts server.py and restarts it if it stops or stops answering.

param([switch]$Remove)
$ErrorActionPreference = "Stop"
$taskName = "AgentsServer"
$root = Split-Path -Parent $MyInvocation.MyCommand.Path

if ($Remove) {
    Unregister-ScheduledTask -TaskName $taskName -Confirm:$false -ErrorAction SilentlyContinue
    Write-Host "Removed. The system will not start by itself anymore (Server.bat still works)."
    exit 0
}

$pythonw = (Get-Command pythonw -ErrorAction SilentlyContinue).Source
if (-not $pythonw) { throw "pythonw was not found on PATH" }

$action = New-ScheduledTaskAction -Execute $pythonw -Argument ('"' + (Join-Path $root "supervisor.py") + '"') -WorkingDirectory $root
$trigger = New-ScheduledTaskTrigger -AtLogOn -User "$env:USERDOMAIN\$env:USERNAME"
$settings = New-ScheduledTaskSettingsSet -ExecutionTimeLimit ([TimeSpan]::Zero) -AllowStartIfOnBatteries `
    -DontStopIfGoingOnBatteries -StartWhenAvailable -MultipleInstances IgnoreNew `
    -RestartCount 10 -RestartInterval (New-TimeSpan -Minutes 1)
$principal = New-ScheduledTaskPrincipal -UserId "$env:USERDOMAIN\$env:USERNAME" -LogonType Interactive -RunLevel Limited

Register-ScheduledTask -TaskName $taskName -Action $action -Trigger $trigger -Settings $settings `
    -Principal $principal -Description "Ron's agents system: keeps server.py running" -Force | Out-Null
Start-ScheduledTask -TaskName $taskName
Write-Host "Installed. The system now starts when you log in and restarts itself if it stops."
Write-Host "After an update, run Restart.bat. Log: logs\supervisor.log"
