# Registers two per-user scheduled tasks that start at logon:
#   "ARGUS Recorder"  runs scripts\record.ps1   (order book and trade recording)
#   "ARGUS Terminal"  runs scripts\terminal.ps1 (paper-trading terminal on 127.0.0.1:8787)
# Remove them with:  "ARGUS Recorder","ARGUS Terminal" | ForEach-Object { Unregister-ScheduledTask -TaskName $_ -Confirm:$false }
$settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -StartWhenAvailable `
    -ExecutionTimeLimit ([TimeSpan]::Zero) -RestartCount 999 -RestartInterval (New-TimeSpan -Minutes 1) -MultipleInstances IgnoreNew
$trigger = New-ScheduledTaskTrigger -AtLogOn -User $env:USERNAME
$tasks = @{
    "ARGUS Recorder" = @("record.ps1", "Records Upbit public order book and trades for ARGUS research. No orders, no keys.")
    "ARGUS Terminal" = @("terminal.ps1", "ARGUS paper-trading terminal on 127.0.0.1:8787. No orders, no keys.")
}
# Stopping a task does not always end the programs it started. End this project's own leftovers
# first, or a second recorder would write the same data twice.
$venv = [regex]::Escape((Join-Path (Split-Path -Parent $PSScriptRoot) ".venv"))
function Stop-ArgusLeftovers {
    Get-CimInstance Win32_Process -Filter "Name='python.exe' OR Name='uv.exe'" |
        Where-Object { $_.CommandLine -match "argus(\.exe`"?)? (stream|live)" -and ($_.Name -eq "uv.exe" -or $_.CommandLine -match $venv) } |
        ForEach-Object { Stop-Process -Id $_.ProcessId -Force -Confirm:$false -ErrorAction SilentlyContinue }
}
foreach ($name in $tasks.Keys) { Stop-ScheduledTask -TaskName $name -ErrorAction SilentlyContinue }
Start-Sleep -Seconds 2
Stop-ArgusLeftovers
foreach ($name in $tasks.Keys) {
    $script = Join-Path $PSScriptRoot $tasks[$name][0]
    $action = New-ScheduledTaskAction -Execute "powershell.exe" -Argument "-NoProfile -WindowStyle Hidden -ExecutionPolicy Bypass -File `"$script`""
    Register-ScheduledTask -TaskName $name -Action $action -Trigger $trigger -Settings $settings -Description $tasks[$name][1] -Force | Out-Null
    Start-ScheduledTask -TaskName $name
}
Get-ScheduledTask -TaskName "ARGUS *" | Select-Object TaskName, State
