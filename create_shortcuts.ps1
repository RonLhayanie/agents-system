# Creates "מערכת הסוכנים" shortcuts with the agents logo on the Desktop and in the Start menu.
#   powershell -ExecutionPolicy Bypass -File create_shortcuts.ps1

$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $MyInvocation.MyCommand.Path
$pythonw = (Get-Command pythonw -ErrorAction SilentlyContinue).Source
if (-not $pythonw) { throw "pythonw was not found on PATH" }
$icon = Join-Path $root "ui\agents.ico"
$name = "מערכת הסוכנים.lnk"
$shell = New-Object -ComObject WScript.Shell

$places = @(
    [Environment]::GetFolderPath("Desktop"),
    (Join-Path ([Environment]::GetFolderPath("StartMenu")) "Programs")
)
foreach ($folder in $places) {
    $link = $shell.CreateShortcut((Join-Path $folder $name))
    $link.TargetPath = $pythonw
    $link.Arguments = '"' + (Join-Path $root "app.py") + '"'
    $link.WorkingDirectory = $root
    $link.IconLocation = "$icon,0"
    $link.Description = "Ron's agents system"
    $link.Save()
    Write-Host "Created $(Join-Path $folder $name)"
}
