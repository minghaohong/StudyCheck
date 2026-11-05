$ErrorActionPreference = "Stop"

$scriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$launcher = Join-Path $scriptDir "web_desktop_app.py"

if (Get-Command py.exe -ErrorAction SilentlyContinue) {
    & py.exe -3.14 $launcher
    exit $LASTEXITCODE
}

if (Get-Command python.exe -ErrorAction SilentlyContinue) {
    & python.exe $launcher
    exit $LASTEXITCODE
}

Write-Error "Python 3 is required to run the StudyCheck web desktop client."
