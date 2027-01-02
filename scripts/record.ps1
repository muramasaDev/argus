# Keeps the Upbit recorder running: starts it, and starts it again if it exits.
# Public market data only. No API key, no orders.
# Registered by scripts/install-recorder-task.ps1; run by hand with:  powershell -File scripts\record.ps1
param(
    [string[]]$Market = @("KRW-BTC", "KRW-ETH", "KRW-ICNT", "KRW-HOME", "KRW-TRUST", "KRW-ZRX", "KRW-POD")
)
$ErrorActionPreference = "Continue"
# Ask Windows not to sleep while this script runs. This is a request from this process only:
# no power setting is changed, and it ends when the script ends.
Add-Type -Namespace Argus -Name Power -MemberDefinition '[DllImport("kernel32.dll")] public static extern uint SetThreadExecutionState(uint esFlags);'
[Argus.Power]::SetThreadExecutionState([uint32]"0x80000001") | Out-Null   # ES_CONTINUOUS | ES_SYSTEM_REQUIRED
$repo = Split-Path -Parent $PSScriptRoot
Set-Location $repo
$logDir = Join-Path $repo "data\logs"
New-Item -ItemType Directory -Force $logDir | Out-Null
$log = Join-Path $logDir "recorder.log"
while ($true) {
    "$(Get-Date -Format o) start $($Market -join ' ')" | Out-File -Append -Encoding utf8 $log
    & uv run argus stream --market @Market *>> $log
    "$(Get-Date -Format o) exited with code $LASTEXITCODE; restarting in 10 s" | Out-File -Append -Encoding utf8 $log
    Start-Sleep -Seconds 10
}
