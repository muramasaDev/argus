# Registers a per-user scheduled task that runs scripts\record.ps1 at logon.
# Remove it with:  Unregister-ScheduledTask -TaskName "ARGUS Recorder" -Confirm:$false
$script = Join-Path $PSScriptRoot "record.ps1"
$action = New-ScheduledTaskAction -Execute "powershell.exe" -Argument "-NoProfile -WindowStyle Hidden -ExecutionPolicy Bypass -File `"$script`""
$trigger = New-ScheduledTaskTrigger -AtLogOn -User $env:USERNAME
$settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -StartWhenAvailable `
    -ExecutionTimeLimit ([TimeSpan]::Zero) -RestartCount 999 -RestartInterval (New-TimeSpan -Minutes 1) -MultipleInstances IgnoreNew
Register-ScheduledTask -TaskName "ARGUS Recorder" -Action $action -Trigger $trigger -Settings $settings `
    -Description "Records Upbit public order book and trades for ARGUS research. No orders, no keys." -Force | Out-Null
Start-ScheduledTask -TaskName "ARGUS Recorder"
Get-ScheduledTask -TaskName "ARGUS Recorder" | Select-Object TaskName, State
