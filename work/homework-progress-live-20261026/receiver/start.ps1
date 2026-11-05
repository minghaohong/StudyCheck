$ErrorActionPreference = "Stop"
Set-Location -LiteralPath $PSScriptRoot
python receiver_server.py --config config.json
