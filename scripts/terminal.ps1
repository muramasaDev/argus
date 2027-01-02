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
# Bybit wallet balance, read-only, the same way: keys stored with set-bybit-keys.ps1 go to this process only.
$bybitFile = Join-Path $env:LOCALAPPDATA "argus\bybit-keys.xml"
if (Test-Path $bybitFile) {
    try {
        $b = Import-Clixml -Path $bybitFile
        $env:ARGUS_BYBIT_KEY = [System.Net.NetworkCredential]::new("", $b.key).Password
        $env:ARGUS_BYBIT_SECRET = [System.Net.NetworkCredential]::new("", $b.secret).Password
        $account += "--bybit"
    } catch {
        "$(Get-Date -Format o) could not read the Bybit key file; its balance is not shown" | Out-File -Append -Encoding utf8 $log
    }
}
while ($true) {
    "$(Get-Date -Format o) start" | Out-File -Append -Encoding utf8 $log
    & uv run argus live --market KRW-BTC KRW-ETH KRW-XRP KRW-HOME KRW-ICNT KRW-TRUST KRW-NEAR KRW-ZRX --port 8787 --no-record @account *>> $log
    "$(Get-Date -Format o) exited with code $LASTEXITCODE; restarting in 10 s" | Out-File -Append -Encoding utf8 $log
    Start-Sleep -Seconds 10
}
