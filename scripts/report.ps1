# Regenerates the reports that depend on recorded data, so they are current when someone looks.
# Writes only report files in the working tree. It does not commit, push, or trade.
$ErrorActionPreference = "Continue"
$repo = Split-Path -Parent $PSScriptRoot
Set-Location $repo
$logDir = Join-Path $repo "data\logs"
New-Item -ItemType Directory -Force $logDir | Out-Null
$log = Join-Path $logDir "report.log"
"$(Get-Date -Format o) start" | Out-File -Append -Encoding utf8 $log
foreach ($cmd in @("exp008", "exp004")) {
    & uv run argus $cmd *>> $log
}
& uv run argus ready *> (Join-Path $logDir "ready.txt")
"$(Get-Date -Format o) done" | Out-File -Append -Encoding utf8 $log
