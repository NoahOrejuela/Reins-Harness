# Shared by every Windows template. Exit codes: 0 launched, 10 not found, 20 failed.
# Works in Windows PowerShell 5.1 and pwsh 7.
$ErrorActionPreference = 'Stop'
$OK = 0; $NOT_FOUND = 10; $FAILED = 20
function Start-Detached([string]$Path, [string[]]$Arguments) {
    try {
        if ($Arguments) { Start-Process -FilePath $Path -ArgumentList $Arguments | Out-Null }
        else { Start-Process -FilePath $Path | Out-Null }
        exit $OK
    } catch { exit $FAILED }
}
