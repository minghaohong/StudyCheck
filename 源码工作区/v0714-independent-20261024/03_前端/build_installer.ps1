param(
  [string]$Channel = "stable",
  [int]$DevBuild = 0
)

$ErrorActionPreference = "Stop"
Set-Location -LiteralPath $PSScriptRoot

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
# SC-15 开发者版：-Channel dev -DevBuild N 时，生效版本是 "{基线}-dev.N"。
# VERSION 文件永远只写基线（正式版号），dev 后缀只进产物与清单。
if ($Channel -notin @("stable", "dev")) {
  throw "Channel 必须是 stable 或 dev：$Channel"
}
if ($Channel -eq "dev") {
  if ($DevBuild -lt 1) {
    throw "开发者版构建必须指定 -DevBuild <正整数>（例如 -DevBuild 1）"
  }
  $version = "$version-dev.$DevBuild"
}
# VERSION 是唯一手改入口（2026-11-09）：构建时以实际版本回写，避免文件长期落后于产物
$versionOnDisk = if (Test-Path -LiteralPath $versionFile) { (Get-Content -LiteralPath $versionFile -Raw).Trim() } else { "" }
# SC-15：开发者版不回写 VERSION（VERSION 只写正式基线）。
if ($Channel -eq "stable" -and $versionOnDisk -ne $version) {
  [System.IO.File]::WriteAllText($versionFile, $version, (New-Object System.Text.UTF8Encoding($false)))
  Write-Host "VERSION synced to $version"
}
$env:STUDYCHECK_VERSION = $version
$env:STUDYCHECK_CHANNEL = $Channel

& powershell -NoProfile -ExecutionPolicy Bypass -File .\prepare_portable_node.ps1
if ($LASTEXITCODE -ne 0) {
  throw "prepare_portable_node.ps1 failed with exit code $LASTEXITCODE"
}

$programFilesX86 = [Environment]::GetFolderPath("ProgramFilesX86")
$programFiles = [Environment]::GetFolderPath("ProgramFiles")
$localPrograms = Join-Path $env:LOCALAPPDATA "Programs"
$candidates = @(
  (Get-Command "ISCC.exe" -ErrorAction SilentlyContinue | Select-Object -ExpandProperty Source -First 1),
  (Join-Path $localPrograms "Inno Setup 6\ISCC.exe"),
  (Join-Path $programFilesX86 "Inno Setup 6\ISCC.exe"),
  (Join-Path $programFiles "Inno Setup 6\ISCC.exe"),
  (Join-Path $programFilesX86 "Inno Setup 5\ISCC.exe"),
  (Join-Path $programFiles "Inno Setup 5\ISCC.exe")
)

$iscc = $candidates | Where-Object { $_ -and (Test-Path -LiteralPath $_) } | Select-Object -First 1
if (-not $iscc) {
  throw "ISCC.exe was not found. Install Inno Setup 6 or add ISCC.exe to PATH."
}

$releaseTarget = if ($env:STUDYCHECK_INSTALLER_RELEASE_ROOT) {
  [System.IO.Path]::GetFullPath($env:STUDYCHECK_INSTALLER_RELEASE_ROOT)
} else {
  $releaseRoot = Split-Path -Parent $PSScriptRoot
  $releaseDirectoryName = "release" + [char]0x5B89 + [char]0x88C5 + [char]0x5305
  Join-Path $releaseRoot $releaseDirectoryName
}
$installer = Join-Path $releaseTarget "StudyCheckSetup-v$version.exe"
$tempOutputRoot = Join-Path $env:TEMP "StudyCheckInstallerBuild"
$tempBuildRoot = Join-Path $tempOutputRoot ([Guid]::NewGuid().ToString("N"))
$tempPackage = Join-Path $tempBuildRoot "StudyCheck"
$tempOutput = Join-Path $tempBuildRoot "installer"
$tempInstaller = Join-Path $tempOutput "StudyCheckSetup-v$version.exe"
# v0.1.7 production installer is ~98.8 MiB.  A hard 100 MiB floor rejected a
# valid, larger v0.1.8 build five times. Keep corruption detection with margin.
$minInstallerBytes = 95MB
$maxAttempts = 5
$lastError = $null
$sha256 = $null
if ((Test-Path -LiteralPath $installer) -and $env:STUDYCHECK_ALLOW_OVERWRITE -ne "1") {
  throw "Installer already exists and will not be overwritten: $installer"
}
$previousPackageTarget = $env:STUDYCHECK_PACKAGE_TARGET
$previousInstallerSourceRoot = $env:STUDYCHECK_INSTALLER_SOURCE_ROOT
$previousInstallerOutputRoot = $env:STUDYCHECK_INSTALLER_OUTPUT_ROOT
$previousInstallerTestMode = $env:STUDYCHECK_INSTALLER_TEST_MODE
$previousInstallerTestRoot = $env:STUDYCHECK_INSTALLER_TEST_ROOT
try {
  $env:STUDYCHECK_INSTALLER_TEST_MODE = "0"
  [Environment]::SetEnvironmentVariable('STUDYCHECK_INSTALLER_TEST_ROOT', $null)
  New-Item -ItemType Directory -Path $tempOutput -Force | Out-Null
  $env:STUDYCHECK_PACKAGE_TARGET = $tempPackage
  $env:STUDYCHECK_INSTALLER_SOURCE_ROOT = $tempPackage
  $env:STUDYCHECK_INSTALLER_OUTPUT_ROOT = $tempOutput
  # 子进程（PyInstaller / ISCC）会把进度写到 stderr，在 $ErrorActionPreference="Stop"
  # 下会被当成终止性错误直接中断构建。这里临时放宽，改用退出码与产物校验判定成败。
  $ErrorActionPreference = "Continue"
  & powershell -NoProfile -ExecutionPolicy Bypass -File .\build_exe.ps1
  if ($LASTEXITCODE -ne 0) {
    throw "build_exe.ps1 failed with exit code $LASTEXITCODE"
  }
  # Keep a plain, updater-readable version marker beside the frozen exe.
  # Windowed PyInstaller executables do not reliably expose stdout, so the
  # updater must not infer the embedded version from self-check output alone.
  $versionMarker = Join-Path $tempPackage "system\version.json"
  @{ version = $version } | ConvertTo-Json | Set-Content -LiteralPath $versionMarker -Encoding UTF8
  for ($attempt = 1; $attempt -le $maxAttempts; $attempt++) {
    if ((Test-Path -LiteralPath $installer) -and $env:STUDYCHECK_ALLOW_OVERWRITE -ne "1") {
      throw "Installer appeared during the build and will not be overwritten: $installer"
    }
    if (Test-Path -LiteralPath $tempInstaller) {
      Remove-Item -LiteralPath $tempInstaller -Force
    }
    Write-Host "Building installer attempt $attempt/$maxAttempts..."
    try {
      & $iscc ".\installer\StudyCheck.iss" "/O$tempOutput" "/FStudyCheckSetup-v$version"
      if (-not (Test-Path -LiteralPath $tempInstaller)) {
        throw "Installer was not generated: $tempInstaller"
      }
      $installerItem = Get-Item -LiteralPath $tempInstaller
      if ($installerItem.Length -lt $minInstallerBytes) {
        throw "Installer is unexpectedly small: $($installerItem.Length) bytes"
      }
      if (-not (Test-Path -LiteralPath $releaseTarget)) {
        New-Item -ItemType Directory -Path $releaseTarget | Out-Null
      }
      Copy-Item -LiteralPath $tempInstaller -Destination $installer
      # 热更新便携包：只打包 system 目录。客户端下载后解压到
      # versions/<version>/system/，就能做到「下载→自检→下次启动生效」，
      # 不再需要跑安装向导、也不打断当前使用。
      $script:portableZip = Join-Path $releaseTarget "StudyCheck-v$version-portable.zip"
      if (Test-Path -LiteralPath $script:portableZip) {
        Remove-Item -LiteralPath $script:portableZip -Force
      }
      # 必须保留 system/ 这一层：客户端按 versions/<版本>/system/StudyCheck.exe 找入口。
      # 注意：.NET Framework 的 ZipFile.CreateFromDirectory 在 Windows 上会写反斜杠条目
      # （system\StudyCheck.exe），客户端按 '/' 校验会判定缺目录。这里用 ZipArchive
      # 显式写正斜杠条目，速度也远快于 Compress-Archive。
      $portableRoot = Join-Path $tempBuildRoot "portable"
      $portableSystem = Join-Path $portableRoot "system"
      if (Test-Path -LiteralPath $portableRoot) {
        Remove-Item -LiteralPath $portableRoot -Recurse -Force
      }
      New-Item -ItemType Directory -Path $portableSystem -Force | Out-Null
      Copy-Item -Path (Join-Path $tempPackage "system\*") -Destination $portableSystem -Recurse -Force
      Add-Type -AssemblyName System.IO.Compression | Out-Null
      Add-Type -AssemblyName System.IO.Compression.FileSystem | Out-Null
      if (Test-Path -LiteralPath $script:portableZip) {
        Remove-Item -LiteralPath $script:portableZip -Force
      }
      $baseDir = (Resolve-Path -LiteralPath $portableRoot).Path.TrimEnd('\')
      $zipStream = [System.IO.File]::Open($script:portableZip, [System.IO.FileMode]::CreateNew)
      try {
        $zipArchive = New-Object System.IO.Compression.ZipArchive($zipStream, [System.IO.Compression.ZipArchiveMode]::Create)
        try {
          foreach ($file in (Get-ChildItem -LiteralPath $portableRoot -Recurse -File -Force)) {
            $entryName = $file.FullName.Substring($baseDir.Length + 1).Replace('\', '/')
            $entry = $zipArchive.CreateEntry($entryName, [System.IO.Compression.CompressionLevel]::Optimal)
            $entryStream = $entry.Open()
            try {
              $inputStream = [System.IO.File]::OpenRead($file.FullName)
              try { $inputStream.CopyTo($entryStream) } finally { $inputStream.Dispose() }
            } finally { $entryStream.Dispose() }
          }
        } finally { $zipArchive.Dispose() }
      } finally { $zipStream.Dispose() }
      $script:portableSha256 = (Get-FileHash -LiteralPath $script:portableZip -Algorithm SHA256).Hash.ToLowerInvariant()
      $script:portableBytes = (Get-Item -LiteralPath $script:portableZip).Length
      $lastError = $null
      break
    } catch {
      $lastError = $_
      if (Test-Path -LiteralPath $tempInstaller) {
        Remove-Item -LiteralPath $tempInstaller -Force
      }
      if ($attempt -lt $maxAttempts) {
        Start-Sleep -Seconds (2 * $attempt)
      }
    }
  }
  if ($lastError) {
    throw $lastError
  }
  $sha256 = (Get-FileHash -LiteralPath $installer -Algorithm SHA256).Hash.ToLowerInvariant()
} finally {
  $ErrorActionPreference = "Stop"
  if ($null -eq $previousPackageTarget) {
    [Environment]::SetEnvironmentVariable('STUDYCHECK_PACKAGE_TARGET', $null)
  } else {
    $env:STUDYCHECK_PACKAGE_TARGET = $previousPackageTarget
  }
  if ($null -eq $previousInstallerSourceRoot) {
    [Environment]::SetEnvironmentVariable('STUDYCHECK_INSTALLER_SOURCE_ROOT', $null)
  } else {
    $env:STUDYCHECK_INSTALLER_SOURCE_ROOT = $previousInstallerSourceRoot
  }
  if ($null -eq $previousInstallerOutputRoot) {
    [Environment]::SetEnvironmentVariable('STUDYCHECK_INSTALLER_OUTPUT_ROOT', $null)
  } else {
    $env:STUDYCHECK_INSTALLER_OUTPUT_ROOT = $previousInstallerOutputRoot
  }
  if ($null -eq $previousInstallerTestMode) {
    [Environment]::SetEnvironmentVariable('STUDYCHECK_INSTALLER_TEST_MODE', $null)
  } else {
    $env:STUDYCHECK_INSTALLER_TEST_MODE = $previousInstallerTestMode
  }
  if ($null -eq $previousInstallerTestRoot) {
    [Environment]::SetEnvironmentVariable('STUDYCHECK_INSTALLER_TEST_ROOT', $null)
  } else {
    $env:STUDYCHECK_INSTALLER_TEST_ROOT = $previousInstallerTestRoot
  }
  if (Test-Path -LiteralPath $tempBuildRoot) {
    Remove-Item -LiteralPath $tempBuildRoot -Recurse -Force -ErrorAction SilentlyContinue
  }
}

Write-Host "Built installer: $installer"
Write-Host "SHA256: $sha256"
if ($script:portableZip) {
  Write-Host "Built portable package: $($script:portableZip)"
  Write-Host "PORTABLE_SHA256: $($script:portableSha256)"
  Write-Host "PORTABLE_BYTES: $($script:portableBytes)"
  # 本地构建不改变正式更新清单；只有发布流程显式启用才生成候选清单。
  # SC-15：开发者版写独立的 update_manifest_dev.json，绝不碰正式清单。
  $manifestFileName = if ($Channel -eq "dev") { "update_manifest_dev.json" } else { "update_manifest.json" }
  $manifestPath = Join-Path $PSScriptRoot $manifestFileName
  if ($env:STUDYCHECK_WRITE_MANIFEST -eq "1" -and (Test-Path -LiteralPath $manifestPath)) {
    $manifest = Get-Content -LiteralPath $manifestPath -Raw -Encoding UTF8 | ConvertFrom-Json
    # 安装包与便携包必须作为同一个不可拆分的发布单元写入清单。
    # 旧脚本只更新 portable_*，会留下上一版本的安装包 URL、哈希和大小，
    # 导致完整安装与后台热更新命中不同版本。
    # 主通道走自有服务器 /updates/（腾讯云），GitHub Release 作为备用源。
    # 2026-10-25 实测：国内到 github.com 的下载链路极不稳定，HEAD 请求都会
    # ConnectionReset / Timeout，服务器侧拉取仅 14KB/s。客户端按 download_urls()
    # 顺序尝试，主源不可达时先白白撞一次超时才开始回落，所以把稳定可达的
    # 自有服务器放第一位；GitHub 仍保留在清单里，并在 Releases 留档。
    $manifest | Add-Member -NotePropertyName version -NotePropertyValue $version -Force
    $manifest | Add-Member -NotePropertyName channel -NotePropertyValue $Channel -Force
    $manifest | Add-Member -NotePropertyName download_url -NotePropertyValue "https://xn--0trse316ksta.top/updates/StudyCheckSetup-v$version.exe" -Force
    $manifest | Add-Member -NotePropertyName fallback_url -NotePropertyValue "https://github.com/minghaohong/StudyCheck/releases/download/v$version/StudyCheckSetup-v$version.exe" -Force
    $manifest | Add-Member -NotePropertyName file_name -NotePropertyValue "StudyCheckSetup-v$version.exe" -Force
    $manifest | Add-Member -NotePropertyName sha256 -NotePropertyValue $sha256 -Force
    $manifest | Add-Member -NotePropertyName file_size_bytes -NotePropertyValue (Get-Item -LiteralPath $installer).Length -Force
    $manifest | Add-Member -NotePropertyName updated_at -NotePropertyValue ([DateTimeOffset]::Now.ToString("yyyy-MM-dd HH:mm:sszzz")) -Force
    $manifest | Add-Member -NotePropertyName portable_url -NotePropertyValue "https://xn--0trse316ksta.top/updates/StudyCheck-v$version-portable.zip" -Force
    $manifest | Add-Member -NotePropertyName portable_fallback_url -NotePropertyValue "https://github.com/minghaohong/StudyCheck/releases/download/v$version/StudyCheck-v$version-portable.zip" -Force
    $manifest | Add-Member -NotePropertyName portable_sha256 -NotePropertyValue $script:portableSha256 -Force
    $manifest | Add-Member -NotePropertyName portable_size_bytes -NotePropertyValue $script:portableBytes -Force
    $manifestJson = $manifest | ConvertTo-Json -Depth 6
    [System.IO.File]::WriteAllText($manifestPath, $manifestJson, (New-Object System.Text.UTF8Encoding($false)))
    Write-Host "Updated manifest with portable package fields: $manifestPath"
  }
}

# 构建后自检（2026-11-09）：版本号三处必须一致，否则明确告警，避免再出现"源码/清单/线上各一个版本"
$verifyScript = Join-Path (Split-Path -Parent $PSScriptRoot) "tools\verify\verify_version.py"
if ((Test-Path -LiteralPath $verifyScript) -and (Get-Command py -ErrorAction SilentlyContinue)) {
  & py -3.14 $verifyScript --installer $installer --channel $Channel
  if ($LASTEXITCODE -ne 0) {
    Write-Warning "版本一致性自检未通过（exit $LASTEXITCODE）：请检查 VERSION / storage\_build_version.py / update_manifest.json"
  }
}

# 清单自动生成（2026-11-26 M2）：按构建产物生成 update_manifest.json，三处不一致即非 0 退出；
# 仅发布流程（STUDYCHECK_WRITE_MANIFEST=1）才写清单，本地构建不改变正式更新清单。
$makeManifestScript = Join-Path (Split-Path -Parent $PSScriptRoot) "tools\release\make_manifest.py"
if (($env:STUDYCHECK_WRITE_MANIFEST -eq "1") -and (Test-Path -LiteralPath $makeManifestScript) -and (Get-Command py -ErrorAction SilentlyContinue)) {
  if ($Channel -eq "dev") {
    & py -3.14 $makeManifestScript --channel dev --dev-version $version
  } else {
    & py -3.14 $makeManifestScript
  }
  if ($LASTEXITCODE -ne 0) {
    Write-Warning "清单自动生成未通过（exit $LASTEXITCODE）：请检查 VERSION / storage\_build_version.py / 构建产物与 update_manifest.json"
  }
}
