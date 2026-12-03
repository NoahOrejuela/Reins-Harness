# Strategy: a Start menu .lnk whose file name matches.
param([Parameter(Mandatory)][string]$Target)
. "$PSScriptRoot\_common.ps1"
$roots = @("$env:APPDATA\Microsoft\Windows\Start Menu\Programs",
           "$env:ProgramData\Microsoft\Windows\Start Menu\Programs")
$pat = "*$([WildcardPattern]::Escape($Target))*.lnk"
$lnk = Get-ChildItem -Path $roots -Filter *.lnk -Recurse -ErrorAction SilentlyContinue |
       Where-Object { $_.Name -like $pat -and $_.Name -notmatch 'uninstall' } |
       Sort-Object { $_.BaseName.Length } | Select-Object -First 1
if (-not $lnk) { exit $NOT_FOUND }
Start-Detached $lnk.FullName
