# Keeps the Upbit recorder running: starts it, and starts it again if it exits.
# Public market data only. No API key, no orders.
# Registered by scripts/install-recorder-task.ps1; run by hand with:  powershell -File scripts\record.ps1
param(
    [string[]]$Market = @("KRW-BTC", "KRW-ETH", "KRW-ICNT", "KRW-HOME", "KRW-TRUST", "KRW-ZRX", "KRW-POD")
)
$ErrorActionPreference = "Continue"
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
