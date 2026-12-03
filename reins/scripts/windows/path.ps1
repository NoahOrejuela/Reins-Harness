# Strategy: an executable on PATH (calc, notepad, msedge if on PATH, wt).
param([Parameter(Mandatory)][string]$Target)
. "$PSScriptRoot\_common.ps1"
# ms-settings: and other URI schemes
if ($Target -match '^ms-settings$') { Start-Detached 'ms-settings:' }
$cmd = Get-Command -Name $Target -CommandType Application -ErrorAction SilentlyContinue | Select-Object -First 1
if (-not $cmd) { exit $NOT_FOUND }
Start-Detached $cmd.Source
