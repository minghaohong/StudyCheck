$ErrorActionPreference = "Stop"
Set-Location -LiteralPath $PSScriptRoot
python report_worker.py --config config.json --once --dry-run
