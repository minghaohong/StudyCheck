$ErrorActionPreference = "Stop"
Set-Location -LiteralPath $PSScriptRoot

$PythonCmd = @("py", "-3.14")

try {
  & $PythonCmd[0] $PythonCmd[1] -m PyInstaller --version | Out-Null
} catch {
  Write-Host "PyInstaller is not installed. Run: py -3.14 -m pip install pyinstaller"
  exit 1
}

if (-not $env:STUDYCHECK_PACKAGE_TARGET) {
  throw "STUDYCHECK_PACKAGE_TARGET must be provided by build_installer.ps1. Expanded packages may only be built in its temporary directory."
}
$packageTarget = [System.IO.Path]::GetFullPath($env:STUDYCHECK_PACKAGE_TARGET)
$target = Split-Path -Parent $packageTarget
$systemTarget = Join-Path $packageTarget "system"
$userDataTarget = Join-Path $packageTarget "user_data"
$appName = "StudyCheck"
$legacyAppName = "HomeworkStudent"
$targetExe = Join-Path $systemTarget "$appName.exe"
$legacyExe = Join-Path $systemTarget "$legacyAppName.exe"
$versionFile = Join-Path $PSScriptRoot "VERSION"
$version = if ($env:STUDYCHECK_VERSION) {
  $env:STUDYCHECK_VERSION.Trim()
} elseif (Test-Path -LiteralPath $versionFile) {
  (Get-Content -LiteralPath $versionFile -Raw).Trim()
} else {
  throw "Missing STUDYCHECK_VERSION and VERSION file."
}
if (-not $version) {
  throw "StudyCheck version is empty."
}
# VERSION 是唯一手改入口（2026-11-09）：构建时以实际版本回写，避免文件长期落后于产物
$versionOnDisk = if (Test-Path -LiteralPath $versionFile) { (Get-Content -LiteralPath $versionFile -Raw).Trim() } else { "" }
# SC-15：只有正式版号（X.Y.Z）才回写 VERSION；dev 构建不碰它。
if ($version -match '^\d+\.\d+\.\d+$' -and $versionOnDisk -ne $version) {
  [System.IO.File]::WriteAllText($versionFile, $version, (New-Object System.Text.UTF8Encoding($false)))
  Write-Host "VERSION synced to $version"
}
$buildVersionModule = Join-Path $PSScriptRoot "storage\_build_version.py"
# SC-15：构建期通道一起烘进 _build_version.py（dev 构建为 "dev"）。
$channel = if ($env:STUDYCHECK_CHANNEL) { $env:STUDYCHECK_CHANNEL } else { "stable" }
if ($channel -notin @("stable", "dev")) { $channel = "stable" }
Set-Content -LiteralPath $buildVersionModule -Encoding UTF8 -Value @("APP_VERSION = `"$version`"", "APP_CHANNEL = `"$channel`"")

$running = @()
$running += Get-Process -Name $appName -ErrorAction SilentlyContinue
$running += Get-Process -Name $legacyAppName -ErrorAction SilentlyContinue
if ($running) {
  Write-Host "Stopping running app before rebuild (best effort)..."
  # Already-installed StudyCheck may run elevated/other session and cannot be stopped here.
  # Build output goes to the release dir and is not locked by the installed app, so only warn.
  $running | Stop-Process -Force -ErrorAction SilentlyContinue
  Start-Sleep -Milliseconds 800
  $stillRunning = @()
  $stillRunning += Get-Process -Name $appName -ErrorAction SilentlyContinue
  $stillRunning += Get-Process -Name $legacyAppName -ErrorAction SilentlyContinue
  if ($stillRunning) {
    Write-Warning ("StudyCheck still running (cannot stop, maybe elevated): " +
      (($stillRunning | ForEach-Object { "$($_.Id)" }) -join ",") +
      "; build continues, close it manually if a later step hits a locked file.")
  }
}

foreach ($exe in @($targetExe, $legacyExe)) {
  if (Test-Path -LiteralPath $exe) {
    Remove-Item -LiteralPath $exe -Force
    Write-Host "Deleted old release exe: $exe"
  }
}
foreach ($oldExe in @((Join-Path $target "$appName.exe"), (Join-Path $target "$legacyAppName.exe"))) {
  if (Test-Path -LiteralPath $oldExe) {
    Remove-Item -LiteralPath $oldExe -Force
    Write-Host "Deleted old flat release exe: $oldExe"
  }
}

& $PythonCmd[0] $PythonCmd[1] -m PyInstaller `
  --noconfirm `
  --clean `
  --windowed `
  --onefile `
  --paths "system\vendor\douyin-downloader" `
  --collect-all "yt_dlp" `
  --collect-all "imageio_ffmpeg" `
  --collect-all "playwright" `
  --collect-all "aiofiles" `
  --collect-all "aiosqlite" `
  --collect-all "gmssl" `
  --collect-all "Cryptodome" `
  --collect-all "webview" `
  --collect-all "cv2" `

  --hidden-import "websocket" `
  --hidden-import "desktop_app" `
  --hidden-import "web_desktop_app" `
  --collect-submodules "auth" `
  --collect-submodules "cli" `
  --collect-submodules "config" `
  --collect-submodules "control" `
  --collect-submodules "core" `
  --collect-submodules "storage" `
  --collect-submodules "workflows" `
  --collect-submodules "learning" `
  --collect-submodules "services" `
  --collect-submodules "web_desktop" `
  --collect-submodules "desktop" `
  --collect-submodules "utils" `
  --icon "system\assets\app_icon.ico" `
  --add-data "web_ui_probe;web_ui_probe" `
  --name $appName `
  client_launcher.py

if (-not (Test-Path -LiteralPath $target)) {
  New-Item -ItemType Directory -Path $target -Force | Out-Null
}
if (-not (Test-Path -LiteralPath $packageTarget)) {
  New-Item -ItemType Directory -Path $packageTarget -Force | Out-Null
}
if (Test-Path -LiteralPath $systemTarget) {
  Remove-Item -LiteralPath $systemTarget -Recurse -Force
}
New-Item -ItemType Directory -Path $systemTarget -Force | Out-Null
foreach ($runtimeDir in @("config", "data", "downloads", "reports", "logs", "imports")) {
  New-Item -ItemType Directory -Path (Join-Path $userDataTarget $runtimeDir) -Force | Out-Null
}
New-Item -ItemType Directory -Path (Join-Path $userDataTarget "runtime") -Force | Out-Null
$releaseConfigTarget = Join-Path $userDataTarget "config"
$seedConfigRoot = if ($env:STUDYCHECK_SEED_CONFIG_ROOT) {
  $env:STUDYCHECK_SEED_CONFIG_ROOT
} else {
  "user_data\config"
}
foreach ($configFile in @("settings.json", "client_settings.json")) {
  $sourceConfigFile = Join-Path $seedConfigRoot $configFile
  if (-not (Test-Path -LiteralPath $sourceConfigFile)) {
    throw "Missing required release seed config: $sourceConfigFile"
  }
  $targetConfigFile = Join-Path $releaseConfigTarget $configFile
  if (-not (Test-Path -LiteralPath $targetConfigFile)) {
    if ($configFile -eq "settings.json") {
      $safeSeed = Get-Content -LiteralPath $sourceConfigFile -Raw | ConvertFrom-Json
      # This identifier is intentionally public. Never ship the server's shared secret.
      $safeSeed.backend_api_token = "studycheck-public-v086"
      $safeSeed | ConvertTo-Json -Depth 20 | Set-Content -LiteralPath $targetConfigFile -Encoding UTF8
    } else {
      Copy-Item -LiteralPath $sourceConfigFile -Destination $targetConfigFile -Force
    }
  }
}
# Ship official connection settings under system/.  This directory is replaced
# on every upgrade, while user_data remains untouched.  The app gives only
# these managed connection keys precedence over retained legacy settings.
$seedSettings = Get-Content -LiteralPath (Join-Path $releaseConfigTarget "settings.json") -Raw | ConvertFrom-Json
$systemConfigTarget = Join-Path $systemTarget "config"
New-Item -ItemType Directory -Path $systemConfigTarget -Force | Out-Null
$managedConnection = [ordered]@{
  backend_base_url = [string]$seedSettings.backend_base_url
  backend_api_token = [string]$seedSettings.backend_api_token
  update_manifest_url = [string]$seedSettings.update_manifest_url
}
$managedConnection | ConvertTo-Json | Set-Content -LiteralPath (Join-Path $systemConfigTarget "settings.json") -Encoding UTF8
$releaseTaskConfigDir = Join-Path $userDataTarget "data\learning_task_configs"
New-Item -ItemType Directory -Path $releaseTaskConfigDir -Force | Out-Null

Copy-Item -LiteralPath "system\rules" -Destination $systemTarget -Recurse -Force
Copy-Item -LiteralPath "system\schemas" -Destination $systemTarget -Recurse -Force
Copy-Item -LiteralPath "system\assets" -Destination $systemTarget -Recurse -Force
# 发布合规：随包分发第三方许可证（FFmpeg GPLv3 + playwright/requests/greenlet/
# yt-dlp/douyin-downloader/node 等）。故意不加 Test-Path 守卫：目录缺失就让构建失败，
# 避免漏发许可文本的包被发布出去。
Copy-Item -LiteralPath "system\licenses" -Destination $systemTarget -Recurse -Force
Copy-Item -LiteralPath "system\vendor" -Destination $systemTarget -Recurse -Force
if (Test-Path -LiteralPath "system\runtime") {
  Copy-Item -LiteralPath "system\runtime" -Destination $systemTarget -Recurse -Force
}
$releaseVendorRoot = Join-Path $systemTarget "vendor\douyin-downloader"
$releaseVendorGit = Join-Path $releaseVendorRoot ".git"
if (Test-Path -LiteralPath $releaseVendorGit) {
  Remove-Item -LiteralPath $releaseVendorGit -Recurse -Force
}
$releaseVendorTests = Join-Path $releaseVendorRoot "tests"
if (Test-Path -LiteralPath $releaseVendorTests) {
  Remove-Item -LiteralPath $releaseVendorTests -Recurse -Force
}
$releaseVendorCookie = Join-Path $releaseVendorRoot ".cookies.json"
if (Test-Path -LiteralPath $releaseVendorCookie) {
  Remove-Item -LiteralPath $releaseVendorCookie -Force
}
# 不只 vendor：Node 自带的 node-gyp 也可能在本机运行后生成 Python 缓存。
# 发布包内任何位置都不应携带 __pycache__ / .pyc。
Get-ChildItem -LiteralPath $systemTarget -Directory -Filter "__pycache__" -Recurse -Force -ErrorAction SilentlyContinue | ForEach-Object {
  Remove-Item -LiteralPath $_.FullName -Recurse -Force
}
Get-ChildItem -LiteralPath $systemTarget -File -Filter "*.pyc" -Recurse -Force -ErrorAction SilentlyContinue | ForEach-Object {
  Remove-Item -LiteralPath $_.FullName -Force
}
Copy-Item -LiteralPath "README_RELEASE_STUDENT.md" -Destination (Join-Path $systemTarget "README.md") -Force

Copy-Item -LiteralPath (Join-Path $PSScriptRoot "dist\$appName.exe") -Destination $systemTarget -Force

foreach ($localBuildPath in @(
  (Join-Path $PSScriptRoot "build"),
  (Join-Path $PSScriptRoot "dist"),
  (Join-Path $PSScriptRoot "$appName.spec")
)) {
  if (Test-Path -LiteralPath $localBuildPath) {
    Remove-Item -LiteralPath $localBuildPath -Recurse -Force
  }
}

foreach ($excludedName in @("data", "downloads", "reports", "config", "__pycache__", "_dev_archive", "cookies", "ui_state")) {
  $legacyPath = Join-Path $target $excludedName
  if (Test-Path -LiteralPath $legacyPath) {
    $legacyItem = Get-Item -LiteralPath $legacyPath -Force
    if ($legacyItem.PSIsContainer) {
      Remove-Item -LiteralPath $legacyPath -Recurse -Force
    } else {
      Remove-Item -LiteralPath $legacyPath -Force
    }
  }
}

Write-Host "Built package: $packageTarget"
Write-Host "Distribute the entire StudyCheck folder."
