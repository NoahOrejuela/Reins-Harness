# Is a process whose name matches the regex running? 0 yes, 10 no.
param([Parameter(Mandatory)][string]$Target)
. "$PSScriptRoot\_common.ps1"
if (Get-Process | Where-Object { $_.ProcessName -match $Target } | Select-Object -First 1) { exit $OK }
exit $NOT_FOUND
