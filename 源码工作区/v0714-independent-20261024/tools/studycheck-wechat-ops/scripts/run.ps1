param(
    [Parameter(ValueFromRemainingArguments = $true)]
    [string[]]$CliArgs
)

$ErrorActionPreference = "Stop"
$SkillRoot = Split-Path -Parent $PSScriptRoot
$Python = Join-Path $SkillRoot ".venv\Scripts\python.exe"
if (-not (Test-Path -LiteralPath $Python)) {
    throw "Skill environment is missing. Run scripts\install.ps1 first."
}
$env:PYTHONIOENCODING = "utf-8"
& $Python (Join-Path $PSScriptRoot "wechat_ops.py") @CliArgs
exit $LASTEXITCODE

