param(
    [Parameter(ValueFromRemainingArguments = $true)]
    [string[]]$CommandArguments
)
$ProjectRoot = Split-Path -Parent $PSScriptRoot
$ProjectPython = Join-Path $ProjectRoot '.venv\Scripts\python.exe'
if (-not (Test-Path -LiteralPath $ProjectPython)) {
    Write-Error "Project Python missing. Run: python `"$ProjectRoot\scripts\bootstrap.py`" --restore"
    exit 1
}
if (-not $CommandArguments -or $CommandArguments.Count -eq 0) {
    $CommandArguments = @('status')
}
$TaskExitCode = 1
Push-Location -LiteralPath $ProjectRoot
try {
    & $ProjectPython -X utf8 -m epistat @CommandArguments
    $TaskExitCode = $LASTEXITCODE
}
finally {
    Pop-Location
}
exit $TaskExitCode
