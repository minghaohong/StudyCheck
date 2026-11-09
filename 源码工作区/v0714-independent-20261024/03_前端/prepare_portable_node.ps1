$ErrorActionPreference = "Stop"
Set-Location -LiteralPath $PSScriptRoot

# Pinned supported LTS runtime. The archive hash is verified against the
# official Node.js SHASUMS256.txt before any file is copied into the package.
$nodeVersion = "24.21.0"
$archiveName = "node-v$nodeVersion-win-x64.zip"
$distributionRoot = "https://nodejs.org/dist/v$nodeVersion"
$runtimeRoot = Join-Path $PSScriptRoot "system\runtime"
$nodeTarget = Join-Path $runtimeRoot "node"
$versionMarker = Join-Path $nodeTarget ".studycheck-node-version"

if ((Test-Path -LiteralPath (Join-Path $nodeTarget "node.exe")) -and
    (Test-Path -LiteralPath (Join-Path $nodeTarget "npm.cmd")) -and
    (Test-Path -LiteralPath $versionMarker) -and
    ((Get-Content -LiteralPath $versionMarker -Raw).Trim() -eq $nodeVersion)) {
  Write-Host "Portable Node.js v$nodeVersion is ready."
  exit 0
}

$tempRoot = Join-Path $env:TEMP ("StudyCheckPortableNode-" + [Guid]::NewGuid().ToString("N"))
$archivePath = Join-Path $tempRoot $archiveName
$checksumsPath = Join-Path $tempRoot "SHASUMS256.txt"
$extractRoot = Join-Path $tempRoot "extract"
try {
  New-Item -ItemType Directory -Path $extractRoot -Force | Out-Null
  Invoke-WebRequest -Uri "$distributionRoot/$archiveName" -OutFile $archivePath -UseBasicParsing
  Invoke-WebRequest -Uri "$distributionRoot/SHASUMS256.txt" -OutFile $checksumsPath -UseBasicParsing
  $checksumLine = Get-Content -LiteralPath $checksumsPath | Where-Object { $_ -match "\s+$([regex]::Escape($archiveName))$" } | Select-Object -First 1
  if (-not $checksumLine) {
    throw "Official checksum for $archiveName was not found."
  }
  $expected = ($checksumLine -split "\s+")[0].ToLowerInvariant()
  $actual = (Get-FileHash -LiteralPath $archivePath -Algorithm SHA256).Hash.ToLowerInvariant()
  if ($actual -ne $expected) {
    throw "Portable Node.js checksum mismatch. Expected $expected, got $actual."
  }
  Expand-Archive -LiteralPath $archivePath -DestinationPath $extractRoot
  $source = Join-Path $extractRoot "node-v$nodeVersion-win-x64"
  if (-not (Test-Path -LiteralPath (Join-Path $source "node.exe"))) {
    throw "Portable Node.js archive did not contain node.exe."
  }
  New-Item -ItemType Directory -Path $runtimeRoot -Force | Out-Null
  if (Test-Path -LiteralPath $nodeTarget) {
    Remove-Item -LiteralPath $nodeTarget -Recurse -Force
  }
  Move-Item -LiteralPath $source -Destination $nodeTarget
  Set-Content -LiteralPath $versionMarker -Encoding ASCII -Value $nodeVersion
  Write-Host "Prepared portable Node.js v$nodeVersion ($actual)."
} finally {
  if (Test-Path -LiteralPath $tempRoot) {
    Remove-Item -LiteralPath $tempRoot -Recurse -Force -ErrorAction SilentlyContinue
  }
}
