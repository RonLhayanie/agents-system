# Restarts the agents system after an update: the supervisor and the server, nothing else.
# With autostart installed, the scheduled task starts the supervisor, which starts the server.
$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $MyInvocation.MyCommand.Path
$port = 8765

$ours = Get-CimInstance Win32_Process -Filter "Name = 'pythonw.exe' OR Name = 'python.exe'" |
    Where-Object { $_.CommandLine -match 'supervisor\.py' -or $_.CommandLine -match '[\\/"\s]server\.py' }
foreach ($p in $ours) { Stop-Process -Id $p.ProcessId -Force -ErrorAction SilentlyContinue }
Write-Host "Stopped $(@($ours).Count) process(es)."
Start-Sleep -Milliseconds 500

if (Get-ScheduledTask -TaskName "AgentsServer" -ErrorAction SilentlyContinue) {
    Start-ScheduledTask -TaskName "AgentsServer"
} else {
    Start-Process -FilePath "pythonw" -ArgumentList ('"' + (Join-Path $root "server.py") + '"') -WorkingDirectory $root
    Write-Host "Autostart is not installed; started the server only (run install_autostart.ps1 to add it)."
}

# Wait until the new server answers, so the page works when you open it.
Write-Host -NoNewline "Waiting for the server"
for ($i = 0; $i -lt 40; $i++) {
    Start-Sleep -Milliseconds 750
    try {
        $r = Invoke-WebRequest -Uri "http://127.0.0.1:$port/api/health" -UseBasicParsing -TimeoutSec 2
        if ($r.StatusCode -eq 200) { Write-Host ""; Write-Host "Server is up. Refresh the page."; exit 0 }
    } catch { }
    Write-Host -NoNewline "."
}
Write-Host ""
Write-Host "The server did not answer within 30 seconds. Check logs\supervisor.log"
