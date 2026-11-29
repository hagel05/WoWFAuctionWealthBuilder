# Starts the sync helper at logon on this PC (for PCs where the scanner does not run).
# Run from the folder that holds WoWFlipSync.exe and config.toml:
#   powershell -ExecutionPolicy Bypass -File install_sync_task.ps1
param([string]$Exe = (Join-Path (Get-Location) "WoWFlipSync.exe"), [string]$TaskName = "WoW Flip Sync")

if (-not (Test-Path $Exe)) { throw "Not found: $Exe" }
# Start it hidden: WoWFlipSync.exe is a console program, so run directly it would
# keep a window open. Logs still go to data\scan.log next to it.
$dir = Split-Path $Exe
$hidden = "-NoProfile -WindowStyle Hidden -Command `"Start-Process -FilePath '$Exe' -WorkingDirectory '$dir' -WindowStyle Hidden`""
$action = New-ScheduledTaskAction -Execute "powershell.exe" -Argument $hidden -WorkingDirectory $dir
$trigger = New-ScheduledTaskTrigger -AtLogOn -User $env:USERNAME
$settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -ExecutionTimeLimit ([TimeSpan]::Zero)
Register-ScheduledTask -TaskName $TaskName -Action $action -Trigger $trigger -Settings $settings -Force | Out-Null
Get-Process WoWFlipSync -ErrorAction SilentlyContinue | Stop-Process -Force  # no duplicates
Start-ScheduledTask -TaskName $TaskName
Write-Host "'$TaskName' runs $Exe hidden at every logon, and is running now. Log: $dir\data\scan.log"
