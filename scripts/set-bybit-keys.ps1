# Stores the Bybit API keys for the read-only balance view. Run it yourself, once:
#   powershell -ExecutionPolicy Bypass -File scripts\set-bybit-keys.ps1
# Make the key on Bybit with read-only permission: the terminal only reads the wallet balance.
# The keys are typed hidden and saved encrypted with Windows DPAPI: only this Windows user on
# this PC can read them back. They are not written to the repository, to logs or to the screen.
# Delete them with:  Remove-Item "$env:LOCALAPPDATA\argus\bybit-keys.xml"
$dir = Join-Path $env:LOCALAPPDATA "argus"
New-Item -ItemType Directory -Force $dir | Out-Null
$key = Read-Host -AsSecureString "Bybit API key"
$secret = Read-Host -AsSecureString "Bybit API secret"
if ($key.Length -eq 0 -or $secret.Length -eq 0) { Write-Host "빈 값입니다. 저장하지 않았습니다."; exit 1 }
@{ key = $key; secret = $secret } | Export-Clixml -Path (Join-Path $dir "bybit-keys.xml")
Write-Host "저장했습니다: $dir\bybit-keys.xml (이 Windows 사용자만 복호화 가능)"
