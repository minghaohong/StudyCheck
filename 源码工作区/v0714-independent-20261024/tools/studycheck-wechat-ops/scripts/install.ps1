param([string]$Python = "")

$ErrorActionPreference = "Stop"
$SkillRoot = Split-Path -Parent $PSScriptRoot
$VenvPath = Join-Path $SkillRoot ".venv"

if (-not $Python) {
    $BundledPython = Join-Path $env:USERPROFILE ".cache\codex-runtimes\codex-primary-runtime\dependencies\python\python.exe"
    $PyLauncher = Get-Command py -ErrorAction SilentlyContinue
    if ($PyLauncher) {
        $Python = $PyLauncher.Source
    }
    elseif (Test-Path -LiteralPath $BundledPython) {
        $Python = $BundledPython
    }
    else {
        throw "Python 3.10-3.13 was not found. Pass -Python with an explicit python.exe path."
    }
}

if (-not (Test-Path -LiteralPath $VenvPath)) {
    if ([System.IO.Path]::GetFileName($Python) -ieq "py.exe") {
        & $Python -3.12 -m venv $VenvPath
        if ($LASTEXITCODE -ne 0) { & $Python -3 -m venv $VenvPath }
    }
    else {
        & $Python -m venv $VenvPath
    }
}

$VenvPython = Join-Path $VenvPath "Scripts\python.exe"
if (-not (Test-Path -LiteralPath $VenvPython)) {
    throw "Unable to create the virtual environment. Install Python 3.10-3.13 and retry."
}

& $VenvPython -m pip install --upgrade pip
& $VenvPython -m pip install -r (Join-Path $SkillRoot "requirements.txt")
& $VenvPython (Join-Path $PSScriptRoot "selftest.py")

