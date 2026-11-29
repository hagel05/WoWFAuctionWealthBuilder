# Moves the scanner from this PC to the server (TrueNAS):
#   1. copies this PC's scan history to the server
#   2. points this PC at the server and starts the "WoW Flip Sync" helper at every logon,
#      so the in-game addon gets the flip list from the server (and your gold goes back to it)
#
# The hourly "WoW Flip Scanner" task on this PC keeps running as a backup until you
# are happy the server works. It no longer touches the addon. Then turn it off with:
#   Unregister-ScheduledTask -TaskName "WoW Flip Scanner" -Confirm:$false
# (or run this script again with -RemoveScannerTask).
#
# Run from the repository folder, with the server's address and the WOWFLIP_API_TOKEN you put in compose.yaml:
#   powershell -ExecutionPolicy Bypass -File scripts\move_to_server.ps1 -Server http://truenas.local:30087 -Token "your-token"
# (use your app's host port, or your reverse-proxy address such as https://wowflip.yourdomain.com)
param(
    [Parameter(Mandatory = $true)][string]$Server,
    [Parameter(Mandatory = $true)][string]$Token,
    [switch]$Replace,
    [switch]$RemoveScannerTask
)
$ErrorActionPreference = "Stop"
$repo = Split-Path $PSScriptRoot
Set-Location $repo
$Server = $Server.TrimEnd("/")
$python = Join-Path $repo ".venv\Scripts\python.exe"
$pythonw = Join-Path $repo ".venv\Scripts\pythonw.exe"
if (-not (Test-Path $python)) { throw "No Python found at $python. Run this from the WoWFAuctionWealthBuilder folder." }

Write-Host "Checking the server at $Server ..."
try {
    $health = Invoke-RestMethod -Uri "$Server/health" -TimeoutSec 15
} catch {
    throw "Can't reach $Server. Is the wowflip app running on TrueNAS? If 'truenas.local' doesn't work, use the IP address from the TrueNAS dashboard, e.g. http://192.168.1.50:30087"
}
Write-Host "  Server is up."

Write-Host "Updating this PC's code ..."
git checkout main
if ($LASTEXITCODE -eq 0) { git pull --ff-only origin main }
if ($LASTEXITCODE -ne 0) { throw "Couldn't update the code with git (see above). Nothing was changed yet." }
& $python -m pip install -q -e .

$task = Get-ScheduledTask -TaskName "WoW Flip Scanner" -ErrorAction SilentlyContinue
if ($task -and $RemoveScannerTask) {
    Write-Host "Removing the hourly 'WoW Flip Scanner' task on this PC ..."
    Stop-ScheduledTask -TaskName "WoW Flip Scanner" -ErrorAction SilentlyContinue
    Unregister-ScheduledTask -TaskName "WoW Flip Scanner" -Confirm:$false
}

# Remember the server and token in .env (never committed; see .gitignore).
$envFile = Join-Path $repo ".env"
$lines = @()
if (Test-Path $envFile) {
    $lines = @(Get-Content $envFile | Where-Object { $_ -notmatch '^\s*(WOWFLIP_SYNC_URL|WOWFLIP_API_TOKEN)\s*=' })
}
$lines += "WOWFLIP_SYNC_URL=$Server"
$lines += "WOWFLIP_API_TOKEN=$Token"
[IO.File]::WriteAllLines($envFile, [string[]]$lines)  # UTF-8 without BOM
$env:WOWFLIP_SYNC_URL = $Server
$env:WOWFLIP_API_TOKEN = $Token

Write-Host "Copying your scan history to the server ..."
$pushArgs = @("-m", "wowflip", "push-history", "--server", $Server)
if ($Replace) { $pushArgs += "--replace" }
& $python @pushArgs
if ($LASTEXITCODE -ne 0) { throw "History was not copied (see the message above). Nothing on the server was changed." }

Write-Host "Starting the sync helper (runs at every logon, checks the server every 5 minutes) ..."
$action = New-ScheduledTaskAction -Execute $pythonw -Argument "-m wowflip sync --loop" -WorkingDirectory $repo
$trigger = New-ScheduledTaskTrigger -AtLogOn -User $env:USERNAME
$settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -ExecutionTimeLimit ([TimeSpan]::Zero)
Register-ScheduledTask -TaskName "WoW Flip Sync" -Action $action -Trigger $trigger -Settings $settings -Force | Out-Null
& $python -m wowflip sync --force
Start-ScheduledTask -TaskName "WoW Flip Sync"

Write-Host ""
Write-Host "Done. The addon now gets its flip list from the server."
if (Get-ScheduledTask -TaskName "WoW Flip Scanner" -ErrorAction SilentlyContinue) {
    Write-Host "This PC's hourly 'WoW Flip Scanner' task still runs as a backup (it no longer updates the addon)."
    Write-Host "Once you're happy the server works, turn it off with:"
    Write-Host '  Unregister-ScheduledTask -TaskName "WoW Flip Scanner" -Confirm:$false'
}
Write-Host "In game, type /reload, then /flip status. Report in a browser: $Server/"
