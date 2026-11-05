$ErrorActionPreference = 'Stop'

$stamp = Get-Date -Format 'yyyyMMdd-HHmmss'
$logPath = Join-Path $env:TEMP "StudyCheck-BOM-Fix-$stamp.log"
$backupRoot = Join-Path $env:LOCALAPPDATA "StudyCheck\repair-backups\bom-$stamp"
$roots = [System.Collections.Generic.List[string]]::new()

function Add-ExistingRoot([string]$Path) {
    if ([string]::IsNullOrWhiteSpace($Path)) { return }
    try { $resolved = (Resolve-Path -LiteralPath $Path -ErrorAction Stop).Path } catch { return }
    if (-not $roots.Contains($resolved)) { $roots.Add($resolved) }
}

Add-ExistingRoot (Join-Path $env:LOCALAPPDATA 'StudyCheck')
Add-ExistingRoot (Join-Path $env:APPDATA 'StudyCheck')
Add-ExistingRoot (Join-Path ([Environment]::GetFolderPath('MyDocuments')) 'StudyCheck')
Add-ExistingRoot (Join-Path ([Environment]::GetFolderPath('MyDocuments')) 'ChatGPT\学习实验平台开发\work\ui-integration-v020-20261008\StudyCheck-source\debug\user_data')

$installCandidates = @(
    (Join-Path $env:LOCALAPPDATA 'Programs\StudyCheck'),
    (Join-Path ${env:ProgramFiles} 'StudyCheck'),
    (Join-Path ${env:ProgramFiles(x86)} 'StudyCheck')
)
foreach ($candidate in $installCandidates) { Add-ExistingRoot $candidate }

New-Item -ItemType Directory -Force -Path $backupRoot | Out-Null
"StudyCheck UTF-8 BOM repair $stamp" | Set-Content -LiteralPath $logPath -Encoding UTF8
"Backup: $backupRoot" | Add-Content -LiteralPath $logPath -Encoding UTF8

$checked = 0
$fixed = 0
foreach ($root in $roots) {
    "Scan: $root" | Add-Content -LiteralPath $logPath -Encoding UTF8
    Get-ChildItem -LiteralPath $root -Recurse -File -Filter '*.json' -ErrorAction SilentlyContinue |
        Where-Object { $_.FullName -notmatch '[\\/]web_client_profile[\\/]' } |
        ForEach-Object {
            $checked++
            $path = $_.FullName
            try {
                $bytes = [System.IO.File]::ReadAllBytes($path)
                if ($bytes.Length -ge 3 -and $bytes[0] -eq 0xEF -and $bytes[1] -eq 0xBB -and $bytes[2] -eq 0xBF) {
                    $safeName = ($path -replace '^[A-Za-z]:', '' -replace '[:*?"<>|]', '_').TrimStart('\\')
                    $backup = Join-Path $backupRoot $safeName
                    New-Item -ItemType Directory -Force -Path (Split-Path -Parent $backup) | Out-Null
                    Copy-Item -LiteralPath $path -Destination $backup -Force
                    $clean = New-Object byte[] ($bytes.Length - 3)
                    [Array]::Copy($bytes, 3, $clean, 0, $clean.Length)
                    [System.IO.File]::WriteAllBytes($path, $clean)
                    $fixed++
                    "Fixed: $path" | Add-Content -LiteralPath $logPath -Encoding UTF8
                }
            } catch {
                "Skipped: $path :: $($_.Exception.Message)" | Add-Content -LiteralPath $logPath -Encoding UTF8
            }
        }
}

"Checked=$checked Fixed=$fixed" | Add-Content -LiteralPath $logPath -Encoding UTF8
Write-Host "StudyCheck repair complete." -ForegroundColor Green
Write-Host "Checked JSON files: $checked"
Write-Host "Fixed BOM files:    $fixed"
Write-Host "Backup folder:       $backupRoot"
Write-Host "Log file:            $logPath"
Write-Host "Close and reopen StudyCheck, then retry self-check."

