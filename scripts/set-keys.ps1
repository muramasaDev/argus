# Stores the Upbit API keys for the real-trading start script. Run it yourself, once:
#   powershell -ExecutionPolicy Bypass -File scripts\set-keys.ps1
# The keys are typed hidden and saved encrypted with Windows DPAPI: only this Windows user on
# this PC can read them back. They are not written to the repository, to logs or to the screen.
# Delete them with:  Remove-Item "$env:LOCALAPPDATA\argus\upbit-keys.xml"
$dir = Join-Path $env:LOCALAPPDATA "argus"
New-Item -ItemType Directory -Force $dir | Out-Null
$access = Read-Host -AsSecureString "Upbit Access key"
$secret = Read-Host -AsSecureString "Upbit Secret key"
if ($access.Length -eq 0 -or $secret.Length -eq 0) { Write-Host "빈 값입니다. 저장하지 않았습니다."; exit 1 }
@{ access = $access; secret = $secret } | Export-Clixml -Path (Join-Path $dir "upbit-keys.xml")
Write-Host "저장했습니다: $dir\upbit-keys.xml (이 Windows 사용자만 복호화 가능)"
Write-Host "다음: powershell -ExecutionPolicy Bypass -File scripts\start-live.ps1 -CheckOnly"
