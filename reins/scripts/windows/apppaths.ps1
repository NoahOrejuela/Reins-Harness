# Strategy: the App Paths registry key (how Win+R finds chrome.exe, msedge.exe, ...).
param([Parameter(Mandatory)][string]$Target)
. "$PSScriptRoot\_common.ps1"
$exe = if ($Target -like '*.exe') { $Target } else { "$Target.exe" }
$sub = "Microsoft\Windows\CurrentVersion\App Paths\$exe"
$keys = "HKCU:\SOFTWARE\$sub", "HKLM:\SOFTWARE\$sub", "HKLM:\SOFTWARE\WOW6432Node\$sub"
foreach ($key in $keys) {
    $item = Get-ItemProperty -LiteralPath $key -ErrorAction SilentlyContinue
    if (-not $item) { continue }
    $path = ([string]$item.'(default)').Trim('"')
    if ($path -and (Test-Path -LiteralPath $path)) { Start-Detached $path }
}
exit $NOT_FOUND
