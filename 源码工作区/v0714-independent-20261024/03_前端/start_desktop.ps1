$ErrorActionPreference = "Stop"
Set-Location -LiteralPath $PSScriptRoot

$knownPythonw = Join-Path $env:LOCALAPPDATA "Programs\Python\Python314\pythonw.exe"
if (Test-Path -LiteralPath $knownPythonw) {
  $pythonw = $knownPythonw
} else {
  $pythonCmd = Get-Command python -ErrorAction Stop
  $pythonDir = Split-Path -Parent $pythonCmd.Source
  $pythonw = Join-Path $pythonDir "pythonw.exe"
}

if (-not (Test-Path -LiteralPath $pythonw)) {
  throw "pythonw.exe not found. Please install Python 3.14 first."
}

Start-Process -FilePath $pythonw -ArgumentList @("desktop_app.py") -WorkingDirectory $PSScriptRoot
