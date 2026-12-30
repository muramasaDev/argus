# Keeps the paper-trading terminal running at http://127.0.0.1:8787.
# It does not record (the recorder task does) and starts with automatic entries off.
# It never sends real orders: it is started without --real and without ARGUS_LIVE.
$ErrorActionPreference = "Continue"
$repo = Split-Path -Parent $PSScriptRoot
Set-Location $repo
$logDir = Join-Path $repo "data\logs"
New-Item -ItemType Directory -Force $logDir | Out-Null
$log = Join-Path $logDir "terminal.log"
# Real account balance, read-only: if keys were stored with set-keys.ps1, hand them to this process only.
# Orders stay simulated; nothing here can send one. Delete the key file to switch the balance panel off.
$keyFile = Join-Path $env:LOCALAPPDATA "argus\upbit-keys.xml"
$account = @()
if (Test-Path $keyFile) {
    try {
        $k = Import-Clixml -Path $keyFile
        $env:ARGUS_UPBIT_ACCESS_KEY = [System.Net.NetworkCredential]::new("", $k.access).Password
        $env:ARGUS_UPBIT_SECRET_KEY = [System.Net.NetworkCredential]::new("", $k.secret).Password
        $account = @("--account")
    } catch {
        "$(Get-Date -Format o) could not read the key file; the real account is not shown" | Out-File -Append -Encoding utf8 $log
    }
}
while ($true) {
    "$(Get-Date -Format o) start" | Out-File -Append -Encoding utf8 $log
    & uv run argus live --market KRW-BTC KRW-ETH KRW-XRP KRW-HOME KRW-ICNT KRW-TRUST KRW-NEAR KRW-ZRX --port 8787 --no-record --no-auto @account *>> $log
    "$(Get-Date -Format o) exited with code $LASTEXITCODE; restarting in 10 s" | Out-File -Append -Encoding utf8 $log
    Start-Sleep -Seconds 10
}
