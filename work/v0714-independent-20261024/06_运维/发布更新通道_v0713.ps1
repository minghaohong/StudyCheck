# 发布 v0.7.13 到腾讯云更新通道（用户已授权：测试完成后直接上线）
# 策略 A（沿用 0.7.12）：发布清单只放安装包地址，不放 portable_* 系列，兼容旧客户端升级路径。
# 服务器保留策略：update 通道只保留最新两个版本（0.7.13 + 0.7.12），旧版删除。
$ErrorActionPreference = 'Stop'
$ver = '0.7.13'
$repo = 'C:\Users\hong2\Documents\ChatGPT\学习实验平台开发\work\v074-full-audit-20261022\StudyCheck_v0.7.4_全量交接_20261022'
$rel = Join-Path $repo 'release安装包'
$installer = Join-Path $rel "StudyCheckSetup-v$ver.exe"
$portable = Join-Path $rel "StudyCheck-v$ver-portable.zip"
foreach ($f in @($installer, $portable)) {
  if (-not (Test-Path -LiteralPath $f)) { throw "缺少产物：$f" }
  if ((Get-Item -LiteralPath $f).Length -lt 100MB) { throw "产物过小，疑似损坏：$f" }
}

# 便携包结构自检（正斜杠 + system/StudyCheck.exe + licenses）
Add-Type -AssemblyName System.IO.Compression | Out-Null
Add-Type -AssemblyName System.IO.Compression.FileSystem | Out-Null
$zip = [System.IO.Compression.ZipFile]::OpenRead($portable)
try {
  $hasExe = [bool]($zip.Entries | Where-Object { $_.FullName -eq 'system/StudyCheck.exe' })
  $backslash = @($zip.Entries | Where-Object { $_.FullName -like '*\*' }).Count
  $entries = $zip.Entries.Count
  $licenses = @($zip.Entries | Where-Object { $_.FullName -like 'system/licenses/*' -and $_.Length -gt 0 }).Count
} finally { $zip.Dispose() }
$sourceAppJs = Join-Path $repo '03_前端\web_ui_probe\app.js'
$appJsText = Get-Content -LiteralPath $sourceAppJs -Raw
$appJsOk = $appJsText.Contains('cloudSyncButton') -and $appJsText.Contains('answerWindow')
if (-not $hasExe) { throw '便携包缺少 system/StudyCheck.exe（正斜杠条目）' }
if ($backslash -gt 0) { throw "便携包含反斜杠条目 $backslash 个，客户端会判缺目录" }
if ($licenses -lt 8) { throw "便携包 licenses 条目不足 8（实际 $licenses）" }
if (-not $appJsOk) { throw '源码 app.js 不是 v0.7.13 最终版（缺 cloudSyncButton/answerWindow）' }

$shaInstaller = (Get-FileHash -LiteralPath $installer -Algorithm SHA256).Hash.ToLowerInvariant()
$shaPortable = (Get-FileHash -LiteralPath $portable -Algorithm SHA256).Hash.ToLowerInvariant()
$mirror = 'https://xn--0trse316ksta.top/updates'
$gh = "https://github.com/minghaohong/StudyCheck/releases/download/v$ver"
$tmp = 'C:\Users\hong2\Documents\deepseek-harness\default-workspace\tmp'

$out = [ordered]@{
  changelog        = (Get-Content (Join-Path $repo '03_前端\update_manifest.json') -Raw -Encoding UTF8 | ConvertFrom-Json).changelog
  force_update     = $false
  version          = $ver
  download_url     = "$mirror/StudyCheckSetup-v$ver.exe"
  fallback_url     = "$gh/StudyCheckSetup-v$ver.exe"
  file_name        = "StudyCheckSetup-v$ver.exe"
  sha256           = $shaInstaller
  file_size_bytes  = (Get-Item -LiteralPath $installer).Length
  updated_at       = (Get-Date).ToString('yyyy-MM-dd HH:mm:sszzz')
}
$manStage = Join-Path $tmp "update_manifest.v$ver.json"
$json = $out | ConvertTo-Json -Depth 6
[System.IO.File]::WriteAllText($manStage, $json, (New-Object System.Text.UTF8Encoding($false)))
Write-Host "manifest staged: $manStage"

ssh -o BatchMode=yes cloud-prod "rm -rf ~/sc-stage-v0713 && mkdir -p ~/sc-stage-v0713"
scp -o BatchMode=yes $installer $portable $manStage 'cloud-prod:/home/ubuntu/sc-stage-v0713/'
$cmd = @'
set -e
cd /opt/studycheck-updates
cp update_manifest.json update_manifest.json.bak-v0713-$(date +%Y%m%d-%H%M%S)
cp /home/ubuntu/sc-stage-v0713/StudyCheckSetup-v0.7.13.exe .
cp /home/ubuntu/sc-stage-v0713/StudyCheck-v0.7.13-portable.zip .
cp /home/ubuntu/sc-stage-v0713/update_manifest.v0.7.13.json update_manifest.json
chown root:root update_manifest.json StudyCheckSetup-v0.7.13.exe StudyCheck-v0.7.13-portable.zip
# 只保留最新两个版本：0.7.13 + 0.7.12（删除 0.7.11 及更早）
for f in StudyCheckSetup-v0.7.11.exe StudyCheck-v0.7.11-portable.zip StudyCheckSetup-v0.7.10.exe StudyCheck-v0.7.10-portable.zip StudyCheckSetup-v0.7.9.exe StudyCheck-v0.7.9-portable.zip StudyCheckSetup-v0.7.8.exe StudyCheck-v0.7.8-portable.zip; do
  [ -e "$f" ] && rm -f "$f" && echo "removed $f"
done
ls -l update_manifest.json StudyCheckSetup-v0.7.13.exe StudyCheck-v0.7.13-portable.zip StudyCheckSetup-v0.7.12.exe StudyCheck-v0.7.12-portable.zip
sha256sum StudyCheckSetup-v0.7.13.exe StudyCheck-v0.7.13-portable.zip
'@
$cmd | ssh -o BatchMode=yes cloud-prod 'sudo -n bash -s'

Write-Host '--- public verify ---'
$m = Invoke-WebRequest -Uri "https://xn--0trse316ksta.top/updates/update_manifest.json?cb=$(Get-Random)" -TimeoutSec 30
$pub = $m.Content | ConvertFrom-Json
Write-Host "manifest version=$($pub.version) sha256=$($pub.sha256) size=$($pub.file_size_bytes)"
Write-Host "portable keys in manifest: $(($pub.PSObject.Properties.Name | Where-Object { $_ -like '*portable*' }) -join ',')"
foreach ($u in @("$mirror/StudyCheckSetup-v$ver.exe")) {
  $h = curl.exe -s -I -m 30 $u | Select-String -Pattern '^HTTP/|^content-length'
  Write-Host "== $u"; $h
}
Write-Host "installer: $installer"
Write-Host "  bytes=$((Get-Item -LiteralPath $installer).Length) sha256=$shaInstaller"
Write-Host "portable: $portable"
Write-Host "  bytes=$((Get-Item -LiteralPath $portable).Length) sha256=$shaPortable entries=$entries hasExe=$hasExe licenses=$licenses appJsFinal=$appJsOk"
