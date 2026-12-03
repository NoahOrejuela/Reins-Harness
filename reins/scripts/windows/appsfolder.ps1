# Strategy: the Start menu's app list (shell:AppsFolder). This is the one that
# reaches Store/UWP apps like Calculator, which have no plain .exe to call.
param([Parameter(Mandatory)][string]$Target)
. "$PSScriptRoot\_common.ps1"
$apps = (New-Object -ComObject Shell.Application).NameSpace('shell:::{4234d49b-0245-4df3-b780-3893943456e1}').Items()
$hit = $apps | Where-Object { $_.Name -eq $Target } | Select-Object -First 1
if (-not $hit) { $hit = $apps | Where-Object { $_.Name -like "*$([WildcardPattern]::Escape($Target))*" } | Select-Object -First 1 }
if (-not $hit) { exit $NOT_FOUND }
Start-Detached 'explorer.exe' @("shell:AppsFolder\$($hit.Path)")
