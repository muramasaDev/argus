# Turns on Windows time synchronisation so the PC clock itself is right.
# Needs an ADMINISTRATOR PowerShell. ARGUS already corrects its own clock in software
# (src/argus/clock.py), so this is optional; it fixes the clock for everything else on the PC.
#   Undo:  Set-Service w32time -StartupType Manual; Stop-Service w32time
if (-not ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
    Write-Error "관리자 권한 PowerShell에서 실행하세요."; exit 1
}
Set-Service w32time -StartupType Automatic
Start-Service w32time
w32tm /config /manualpeerlist:"time.google.com,0x9 time.cloudflare.com,0x9 time.windows.com,0x9" /syncfromflags:manual /update
w32tm /resync /force
w32tm /query /status
