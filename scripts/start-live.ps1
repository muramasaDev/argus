# Starts ARGUS in REAL-order mode. Run it yourself; nothing registers or starts it automatically.
#   powershell -ExecutionPolicy Bypass -File scripts\start-live.ps1 -CheckOnly        # keys, fee, balance; no orders
#   powershell -ExecutionPolicy Bypass -File scripts\start-live.ps1 -Smoke            # one small real buy and its sell
#   powershell -ExecutionPolicy Bypass -File scripts\start-live.ps1 -Strategy S-00X   # real orders
# Keys come from the DPAPI file written by scripts\set-keys.ps1 and exist only in this process.
# The real terminal listens on 127.0.0.1:8788; the paper terminal stays on 8787.
param(
    [string]$Strategy,
    [switch]$CheckOnly,
    [switch]$Smoke,
    [int]$Krw = 6000,
    [int]$Port = 8788
)
$ErrorActionPreference = "Stop"
$repo = Split-Path -Parent $PSScriptRoot
Set-Location $repo
$keyFile = Join-Path $env:LOCALAPPDATA "argus\upbit-keys.xml"
if (-not (Test-Path $keyFile)) { Write-Host "키가 없습니다. 먼저 scripts\set-keys.ps1 을 실행하세요."; exit 2 }
$k = Import-Clixml -Path $keyFile
$env:ARGUS_UPBIT_ACCESS_KEY = [System.Net.NetworkCredential]::new("", $k.access).Password
$env:ARGUS_UPBIT_SECRET_KEY = [System.Net.NetworkCredential]::new("", $k.secret).Password
$ErrorActionPreference = "Continue"

Write-Host "== 키 점검 (읽기 전용, 주문 없음) =="
& uv run argus keycheck
if ($LASTEXITCODE -ne 0) { Write-Host "키 점검 실패. 실거래를 시작하지 않습니다."; exit 2 }
if ($CheckOnly) { exit 0 }

if ($Smoke) {
    Write-Host ""
    Write-Host "연결 시험: KRW-BTC를 실제 돈 $Krw 원어치 시장가로 사고 곧바로 팝니다. 비용은 수수료와 호가 차이입니다."
    $typed = Read-Host "보내려면 I-ACCEPT-REAL-ORDERS 를 그대로 입력"
    if ($typed -cne "I-ACCEPT-REAL-ORDERS") { Write-Host "입력이 다릅니다. 주문을 보내지 않습니다."; exit 2 }
    $env:ARGUS_LIVE = $typed
    & uv run argus smoke --krw $Krw
    exit $LASTEXITCODE
}

if (-not $Strategy) { Write-Host "-Strategy <전략 ID> 가 필요합니다."; exit 2 }
Write-Host ""
Write-Host "지금부터 실제 돈으로 주문이 나갑니다. 전략: $Strategy, 한도: config\live.toml"
$typed = Read-Host "계속하려면 I-ACCEPT-REAL-ORDERS 를 그대로 입력"
if ($typed -cne "I-ACCEPT-REAL-ORDERS") { Write-Host "입력이 다릅니다. 시작하지 않습니다."; exit 2 }
$env:ARGUS_LIVE = $typed

Add-Type -Namespace Argus -Name Power -MemberDefinition '[DllImport("kernel32.dll")] public static extern uint SetThreadExecutionState(uint esFlags);'
[Argus.Power]::SetThreadExecutionState([uint32]"0x80000001") | Out-Null   # keep the PC awake while this runs
$logDir = Join-Path $repo "data\logs"
New-Item -ItemType Directory -Force $logDir | Out-Null
$log = Join-Path $logDir "live-real.log"
while ($true) {
    "$(Get-Date -Format o) start $Strategy" | Out-File -Append -Encoding utf8 $log
    Write-Host "실거래 터미널: http://127.0.0.1:$Port  (끝내려면 Ctrl+C, 신규 주문만 막으려면 data\KILL 파일 생성)"
    & uv run argus live --real --strategy $Strategy --port $Port 2>&1 | Tee-Object -Append -FilePath $log
    $code = $LASTEXITCODE
    "$(Get-Date -Format o) exited with code $code" | Out-File -Append -Encoding utf8 $log
    # Code 2 means the start was refused (a gate condition, or an order whose outcome is unknown).
    # That needs a person, so it is not retried.
    if ($code -eq 2 -or $code -eq 0) { Write-Host "종료 코드 $code. 다시 시작하지 않습니다."; exit $code }
    Write-Host "비정상 종료(코드 $code). 10초 뒤 다시 시작합니다."
    Start-Sleep -Seconds 10
}
