# Keeps the paper-trading terminal running at http://127.0.0.1:8787.
# It does not record (the recorder task does) and starts with automatic entries off.
$ErrorActionPreference = "Continue"
$repo = Split-Path -Parent $PSScriptRoot
Set-Location $repo
$logDir = Join-Path $repo "data\logs"
New-Item -ItemType Directory -Force $logDir | Out-Null
$log = Join-Path $logDir "terminal.log"
while ($true) {
    "$(Get-Date -Format o) start" | Out-File -Append -Encoding utf8 $log
    & uv run argus live --port 8787 --no-record --no-auto *>> $log
    "$(Get-Date -Format o) exited with code $LASTEXITCODE; restarting in 10 s" | Out-File -Append -Encoding utf8 $log
    Start-Sleep -Seconds 10
}
