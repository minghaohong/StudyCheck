# 生成更新清单（默认只生成、不发布）
#
# 为什么要重写：
#   原来的 发布更新通道_v0713.ps1 把版本号（0.7.13）、仓库路径、临时目录全写死，
#   还带 git push / scp / 切清单等副作用。发 0.9.9 时只要漏改一处，就会发布错的
#   版本号或错的哈希，而客户端只会看到「校验失败」。这里拆成「只生成 + 严格自检」，
#   发布仍是单独一步、需要显式执行。
#
# 用法：
#   powershell -File make_update_manifest.ps1 -Version 0.9.9
#   powershell -File make_update_manifest.ps1 -Version 0.9.9 -NoPortable
#
# 输出：
#   06_运维/update_manifest.v<版本>.json（UTF-8 无 BOM）
#
# 兼容性说明：
#   清单里同时写 download_* 与 portable_*。旧客户端只读它认识的字段，多出来的键
#   会被忽略，所以不影响 0.8.x 的升级路径；新客户端则能走热更新。

param(
  [Parameter(Mandatory = $true)][string]$Version,
  [string]$RepoRoot = "",
  [string]$OutFile = "",
  [switch]$NoPortable,
  [int]$MinMegabytes = 100
)

$ErrorActionPreference = 'Stop'

if (-not $RepoRoot) {
  $RepoRoot = (Resolve-Path (Join-Path $PSScriptRoot '..')).Path
}
$release = Join-Path $RepoRoot 'release安装包'
$installer = Join-Path $release "StudyCheckSetup-v$Version.exe"
$portable = Join-Path $release "StudyCheck-v$Version-portable.zip"

foreach ($file in @($installer, $portable)) {
  if (-not (Test-Path -LiteralPath $file)) { throw "缺少产物：$file" }
  $sizeMb = [math]::Round((Get-Item -LiteralPath $file).Length / 1MB, 1)
  if ($sizeMb -lt $MinMegabytes) { throw "产物过小，疑似损坏：$file（$sizeMb MB）" }
}

# 便携包结构自检：客户端只认正斜杠条目，缺 system/StudyCheck.exe 会判成坏包
Add-Type -AssemblyName System.IO.Compression | Out-Null
Add-Type -AssemblyName System.IO.Compression.FileSystem | Out-Null
$zip = [System.IO.Compression.ZipFile]::OpenRead($portable)
try {
  $entries = $zip.Entries.Count
  $hasExe = [bool]($zip.Entries | Where-Object { $_.FullName -eq 'system/StudyCheck.exe' })
  $backslash = @($zip.Entries | Where-Object { $_.FullName -like '*\*' }).Count
  $licenses = @($zip.Entries | Where-Object { $_.FullName -like 'system/licenses/*' -and $_.Length -gt 0 }).Count
} finally { $zip.Dispose() }

if (-not $hasExe) { throw '便携包缺少 system/StudyCheck.exe（正斜杠条目）' }
if ($backslash -gt 0) { throw "便携包含反斜杠条目 $backslash 个，客户端会判缺目录" }
if ($licenses -lt 8) { throw "便携包 licenses 条目不足 8（实际 $licenses）" }

# 源码自检：防止拿旧版源码构建的包发出去
$appJs = Join-Path $RepoRoot '03_前端\web_ui_probe\app.js'
$appJsText = Get-Content -LiteralPath $appJs -Raw -Encoding UTF8
foreach ($marker in @('cloudSyncButton', 'mergeCloudResults')) {
  if (-not $appJsText.Contains($marker)) { throw "源码 app.js 缺少标记 $marker，疑似不是当前版本" }
}

$shaInstaller = (Get-FileHash -LiteralPath $installer -Algorithm SHA256).Hash.ToLowerInvariant()
$shaPortable = (Get-FileHash -LiteralPath $portable -Algorithm SHA256).Hash.ToLowerInvariant()

$changelogFile = Join-Path $RepoRoot '03_前端\update_manifest.json'
$changelog = "StudyCheck v$Version"
if (Test-Path -LiteralPath $changelogFile) {
  try {
    $draft = Get-Content -LiteralPath $changelogFile -Raw -Encoding UTF8 | ConvertFrom-Json
    if ($draft.changelog) { $changelog = [string]$draft.changelog }
  } catch { }
}

$mirror = 'https://xn--0trse316ksta.top/updates'
$github = "https://github.com/minghaohong/StudyCheck/releases/download/v$Version"

$manifest = [ordered]@{
  version         = $Version
  download_url    = "$mirror/StudyCheckSetup-v$Version.exe"
  fallback_url    = "$github/StudyCheckSetup-v$Version.exe"
  file_name       = "StudyCheckSetup-v$Version.exe"
  sha256          = $shaInstaller
  file_size_bytes = (Get-Item -LiteralPath $installer).Length
  changelog       = $changelog
  force_update    = $false
  updated_at      = (Get-Date).ToString('yyyy-MM-dd HH:mm:sszzz')
}

if (-not $NoPortable) {
  $manifest['portable_url'] = "$mirror/StudyCheck-v$Version-portable.zip"
  $manifest['portable_fallback_url'] = "$github/StudyCheck-v$Version-portable.zip"
  $manifest['portable_sha256'] = $shaPortable
  $manifest['portable_size_bytes'] = (Get-Item -LiteralPath $portable).Length
}

if (-not $OutFile) {
  $OutFile = Join-Path $PSScriptRoot "update_manifest.v$Version.json"
}
$json = $manifest | ConvertTo-Json -Depth 6
[System.IO.File]::WriteAllText($OutFile, $json, (New-Object System.Text.UTF8Encoding($false)))

Write-Host "manifest 已生成：$OutFile"
Write-Host "  version        = $Version"
Write-Host "  installer      = $((Get-Item -LiteralPath $installer).Length) bytes / $shaInstaller"
Write-Host "  portable       = $((Get-Item -LiteralPath $portable).Length) bytes / $shaPortable"
Write-Host "  portable 条目  = $entries（licenses $licenses）"
Write-Host "  hot update     = $(-not $NoPortable)"
Write-Host ""
Write-Host "下一步（未执行，需显式操作）："
Write-Host "  1) 上传两个产物到 /opt/studycheck-updates 并备份旧清单"
Write-Host "  2) 校验远端 sha256 与下载可用"
Write-Host "  3) 最后替换 update_manifest.json"
