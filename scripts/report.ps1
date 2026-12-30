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
# The forward record of new futures listings (EXP-025) reads last month's public files: once a month, from the 3rd on.
$mark = Join-Path $logDir ("exp025-" + (Get-Date -Format "yyyy-MM") + ".done")
if ((Get-Date).Day -ge 3 -and (Get-Date).Year -ge 2027 -and -not (Test-Path $mark)) {
    & uv run argus exp025 --fetch *>> $log
    if ($LASTEXITCODE -eq 0) { "done" | Out-File -Encoding utf8 $mark }
}
& uv run argus ready *> (Join-Path $logDir "ready.txt")
"$(Get-Date -Format o) done" | Out-File -Append -Encoding utf8 $log
