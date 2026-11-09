$ErrorActionPreference = "Stop"

$projectRoot = [IO.Path]::GetFullPath((Join-Path $PSScriptRoot "..\..\debug"))
$installerScript = Join-Path $projectRoot "installer\StudyCheck.iss"
$formalBuildScript = Join-Path $projectRoot "build_installer.ps1"
$protectedInstallRoot = "D:\StudyCheck"
$protectedUserData = Join-Path $protectedInstallRoot "user_data"
$formalRegistryPath = "HKCU:\Software\StudyCheck"
$formalShortcut = Join-Path $env:APPDATA "Microsoft\Windows\Start Menu\Programs\StudyCheck.lnk"
$testBase = Join-Path $env:TEMP "StudyCheckInstallerTests"
$testRoot = Join-Path $testBase ([Guid]::NewGuid().ToString("N"))
$sourceRoot = Join-Path $testRoot "source"
$outputRoot = Join-Path $testRoot "build"
$installRoot = Join-Path $testRoot "installed"
$installerPath = Join-Path $outputRoot "StudyCheckSetup-test.exe"
$formalCompilePath = Join-Path $outputRoot "StudyCheckSetup-formal-compile-test.exe"
$outsideLog = Join-Path $testRoot "outside.log"
$insideLog = Join-Path $testRoot "inside.log"

function Get-IsccPath {
  $programFilesX86 = [Environment]::GetFolderPath("ProgramFilesX86")
  $programFiles = [Environment]::GetFolderPath("ProgramFiles")
  $localPrograms = Join-Path $env:LOCALAPPDATA "Programs"
  $candidates = @(
    (Get-Command "ISCC.exe" -ErrorAction SilentlyContinue | Select-Object -ExpandProperty Source -First 1),
    (Join-Path $localPrograms "Inno Setup 6\ISCC.exe"),
    (Join-Path $programFilesX86 "Inno Setup 6\ISCC.exe"),
    (Join-Path $programFiles "Inno Setup 6\ISCC.exe")
  )
  $result = $candidates | Where-Object { $_ -and (Test-Path -LiteralPath $_) } | Select-Object -First 1
  if (-not $result) {
    throw "ISCC.exe was not found."
  }
  return $result
}

function Get-InstallerPageClasses([string]$Installer, [string[]]$Arguments) {
  Add-Type -AssemblyName UIAutomationClient
  Add-Type -AssemblyName UIAutomationTypes
  $beforeIds = @(Get-Process | Select-Object -ExpandProperty Id)
  $starter = Start-Process -FilePath $Installer -ArgumentList $Arguments -PassThru
  $windowProcess = $null
  try {
    for ($attempt = 0; $attempt -lt 80; $attempt++) {
      Start-Sleep -Milliseconds 250
      $windowProcess = Get-Process -ErrorAction SilentlyContinue | Where-Object {
        $beforeIds -notcontains $_.Id -and
        $_.MainWindowHandle -ne 0 -and
        $_.MainWindowTitle.Contains("StudyCheck 0.0.0-test")
      } | Select-Object -First 1
      if ($windowProcess) {
        break
      }
    }
    if (-not $windowProcess) {
      throw "The installer window was not found."
    }
    $root = [Windows.Automation.AutomationElement]::FromHandle($windowProcess.MainWindowHandle)
    return @($root.FindAll(
      [Windows.Automation.TreeScope]::Descendants,
      [Windows.Automation.Condition]::TrueCondition
    ) | ForEach-Object { $_.Current.ClassName } | Where-Object { $_ })
  } finally {
    if ($windowProcess) {
      Stop-Process -Id $windowProcess.Id -Force -ErrorAction SilentlyContinue
    }
    if ($starter -and -not $starter.HasExited) {
      Stop-Process -Id $starter.Id -Force -ErrorAction SilentlyContinue
    }
  }
}

function Get-DirectoryRootSnapshot([string]$Root) {
  if (-not (Test-Path -LiteralPath $Root)) {
    return "<missing>"
  }
  $item = Get-Item -LiteralPath $Root -Force
  return "$($item.CreationTimeUtc.Ticks)|$($item.LastWriteTimeUtc.Ticks)|$($item.Attributes)"
}

function Get-FileSnapshot([string]$Path) {
  if (-not (Test-Path -LiteralPath $Path)) {
    return "<missing>"
  }
  $item = Get-Item -LiteralPath $Path -Force
  return "$($item.Length)|$($item.LastWriteTimeUtc.Ticks)"
}

function Get-HashedFileSnapshot([string]$Path) {
  if (-not (Test-Path -LiteralPath $Path)) {
    return "<missing>"
  }
  $item = Get-Item -LiteralPath $Path -Force
  return "$($item.Length)|$($item.LastWriteTimeUtc.Ticks)|$((Get-FileHash -LiteralPath $Path -Algorithm SHA256).Hash)"
}

function Get-RegistrySnapshot([string]$Path) {
  if (-not (Test-Path -LiteralPath $Path)) {
    return "<missing>"
  }
  $value = Get-ItemProperty -LiteralPath $Path
  return ($value.PSObject.Properties |
    Where-Object { $_.Name -notmatch '^PS' } |
    Sort-Object Name |
    ForEach-Object { "$($_.Name)=$($_.Value)" }) -join "`n"
}

function Get-ShortcutSnapshot([string]$Path) {
  if (-not (Test-Path -LiteralPath $Path)) {
    return "<missing>"
  }
  $shell = New-Object -ComObject WScript.Shell
  $shortcut = $shell.CreateShortcut($Path)
  return @(
    "Target=$($shortcut.TargetPath)",
    "Arguments=$($shortcut.Arguments)",
    "WorkingDirectory=$($shortcut.WorkingDirectory)",
    "IconLocation=$($shortcut.IconLocation)",
    "File=$((Get-FileHash -LiteralPath $Path -Algorithm SHA256).Hash)"
  ) -join "`n"
}

function Get-ProtectedSnapshot {
  Write-Host "Snapshot: user_data root"
  $userData = Get-DirectoryRootSnapshot $protectedUserData
  Write-Host "Snapshot: configuration hashes"
  $settings = Get-HashedFileSnapshot (Join-Path $protectedUserData "config\settings.json")
  $clientSettings = Get-HashedFileSnapshot (Join-Path $protectedUserData "config\client_settings.json")
  Write-Host "Snapshot: installed program and uninstaller"
  $program = Get-FileSnapshot (Join-Path $protectedInstallRoot "system\StudyCheck.exe")
  $uninstallerExe = Get-FileSnapshot (Join-Path $protectedInstallRoot "unins000.exe")
  $uninstallerData = Get-FileSnapshot (Join-Path $protectedInstallRoot "unins000.dat")
  Write-Host "Snapshot: registry and shortcut"
  $registry = Get-RegistrySnapshot $formalRegistryPath
  $shortcut = Get-ShortcutSnapshot $formalShortcut
  return [ordered]@{
    UserData = $userData
    Settings = $settings
    ClientSettings = $clientSettings
    Program = $program
    UninstallerExe = $uninstallerExe
    UninstallerData = $uninstallerData
    Registry = $registry
    Shortcut = $shortcut
  }
}

function Assert-SnapshotEqual($Before, $After, [string]$Stage) {
  foreach ($name in $Before.Keys) {
    if ($Before[$name] -cne $After[$name]) {
      throw "Protected state changed after $Stage`: $name"
    }
  }
}

function Remove-DirectoryIfOwned([string]$Path) {
  if (-not (Test-Path -LiteralPath $Path)) {
    return
  }
  $fullPath = [IO.Path]::GetFullPath($Path).TrimEnd([char]92)
  $fullBase = [IO.Path]::GetFullPath($testBase).TrimEnd([char]92) + [char]92
  if (-not $fullPath.StartsWith($fullBase, [StringComparison]::OrdinalIgnoreCase)) {
    throw "Refusing to clean a path outside the owned test root: $fullPath"
  }
  [IO.Directory]::Delete($fullPath, $true)
}

$previousEnvironment = @{
  Version = $env:STUDYCHECK_VERSION
  SourceRoot = $env:STUDYCHECK_INSTALLER_SOURCE_ROOT
  OutputRoot = $env:STUDYCHECK_INSTALLER_OUTPUT_ROOT
  TestMode = $env:STUDYCHECK_INSTALLER_TEST_MODE
  TestRoot = $env:STUDYCHECK_INSTALLER_TEST_ROOT
}
$before = Get-ProtectedSnapshot
$testStarted = Get-Date
$testResult = $null

try {
  $tokens = $null
  $parseErrors = $null
  [Management.Automation.Language.Parser]::ParseFile(
    $formalBuildScript,
    [ref]$tokens,
    [ref]$parseErrors
  ) | Out-Null
  if ($parseErrors.Count -ne 0) {
    throw "build_installer.ps1 has PowerShell parse errors."
  }
  $formalBuildContent = [IO.File]::ReadAllText($formalBuildScript)
  if (-not $formalBuildContent.Contains('$env:STUDYCHECK_INSTALLER_TEST_MODE = "0"') -or
      -not $formalBuildContent.Contains('Remove-Item Env:\STUDYCHECK_INSTALLER_TEST_ROOT')) {
    throw "The formal build does not force production installer mode."
  }

  $systemSource = Join-Path $sourceRoot "system"
  $rulesSource = Join-Path $systemSource "rules"
  $configSource = Join-Path $sourceRoot "user_data\config"
  New-Item -ItemType Directory -Path $rulesSource, $configSource, $outputRoot -Force | Out-Null

  $testProgramSource = Join-Path $testRoot "StudyCheckTestProgram.cs"
  Set-Content -LiteralPath $testProgramSource -Encoding UTF8 -Value @"
using System;
internal static class Program
{
    public static int Main() { return 0; }
}
"@
  $csc = Join-Path ([Runtime.InteropServices.RuntimeEnvironment]::GetRuntimeDirectory()) "csc.exe"
  if (-not (Test-Path -LiteralPath $csc)) {
    $csc = @(
      "$env:WINDIR\Microsoft.NET\Framework64\v4.0.30319\csc.exe",
      "$env:WINDIR\Microsoft.NET\Framework\v4.0.30319\csc.exe"
    ) | Where-Object { Test-Path -LiteralPath $_ } | Select-Object -First 1
  }
  if (-not $csc) {
    throw "The C# compiler was not found in the PowerShell runtime or .NET Framework."
  }
  & $csc /nologo /target:exe "/out:$systemSource\StudyCheck.exe" $testProgramSource
  if ($LASTEXITCODE -ne 0) {
    throw "The test program build failed with exit code $LASTEXITCODE."
  }
  Set-Content -LiteralPath (Join-Path $rulesSource "test_rule.md") -Encoding UTF8 -Value "installer isolation test"
  Set-Content -LiteralPath (Join-Path $configSource "settings.json") -Encoding UTF8 -Value "{}"
  Set-Content -LiteralPath (Join-Path $configSource "client_settings.json") -Encoding UTF8 -Value "{}"

  $env:STUDYCHECK_VERSION = "0.0.0-test"
  $env:STUDYCHECK_INSTALLER_SOURCE_ROOT = $sourceRoot
  $env:STUDYCHECK_INSTALLER_OUTPUT_ROOT = $outputRoot
  $env:STUDYCHECK_INSTALLER_TEST_MODE = "0"
  Remove-Item Env:\STUDYCHECK_INSTALLER_TEST_ROOT -ErrorAction SilentlyContinue
  $iscc = Get-IsccPath
  & $iscc $installerScript "/O$outputRoot" "/FStudyCheckSetup-formal-compile-test"
  if ($LASTEXITCODE -ne 0 -or -not (Test-Path -LiteralPath $formalCompilePath)) {
    throw "The formal installer branch failed to compile."
  }
  $manualClasses = Get-InstallerPageClasses $formalCompilePath @("/SP-", "/LANG=chinesesimp")
  if ($manualClasses -notcontains "TNewPathEdit") {
    throw "The formal manual installer did not show the directory page."
  }
  $autoUpdateClasses = Get-InstallerPageClasses $formalCompilePath @("/SP-", "/AUTOUPDATE", "/LANG=chinesesimp")
  if ($autoUpdateClasses -contains "TNewPathEdit") {
    throw "The formal auto-update installer did not skip the directory page."
  }

  $env:STUDYCHECK_INSTALLER_TEST_MODE = "1"
  $env:STUDYCHECK_INSTALLER_TEST_ROOT = $testRoot
  & $iscc $installerScript "/O$outputRoot" "/FStudyCheckSetup-test"
  if ($LASTEXITCODE -ne 0 -or -not (Test-Path -LiteralPath $installerPath)) {
    throw "The test installer build failed."
  }
  if ((Get-Item -LiteralPath $installerPath).Length -lt 1MB) {
    throw "The test installer is unexpectedly small."
  }

  $outside = Start-Process -FilePath $installerPath -ArgumentList @(
    "/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART", "/DIR=$protectedInstallRoot", "/LOG=$outsideLog"
  ) -PassThru -Wait
  if ($outside.ExitCode -eq 0) {
    if (-not (Test-Path -LiteralPath $outsideLog) -or
        -not (Select-String -LiteralPath $outsideLog -SimpleMatch "Test installer rejected an out-of-root /DIR target." -Quiet)) {
      throw "The out-of-root installation was not rejected."
    }
  }
  if ((Test-Path -LiteralPath $outsideLog) -and
      (Select-String -LiteralPath $outsideLog -SimpleMatch "Dest filename: D:\StudyCheck" -Quiet)) {
    throw "The rejected installation log contains a write to D:\StudyCheck."
  }
  Assert-SnapshotEqual $before (Get-ProtectedSnapshot) "the out-of-root test"

  $inside = Start-Process -FilePath $installerPath -ArgumentList @(
    "/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART", "/DIR=$installRoot", "/LOG=$insideLog"
  ) -PassThru -Wait
  if ($inside.ExitCode -ne 0) {
    throw "The isolated installation failed with exit code $($inside.ExitCode)."
  }
  if ((Test-Path -LiteralPath $insideLog) -and
      (Select-String -LiteralPath $insideLog -SimpleMatch "Dest filename: D:\StudyCheck" -Quiet)) {
    throw "The isolated installation log contains a write to D:\StudyCheck."
  }
  $installedProgram = Join-Path $installRoot "system\StudyCheck.exe"
  $installedRule = Join-Path $installRoot "system\rules\test_rule.md"
  if (-not (Test-Path -LiteralPath $installedProgram) -or -not (Test-Path -LiteralPath $installedRule)) {
    throw "The isolated installation is missing expected files."
  }
  if ((Get-FileHash -LiteralPath $installedProgram -Algorithm SHA256).Hash -cne
      (Get-FileHash -LiteralPath (Join-Path $systemSource "StudyCheck.exe") -Algorithm SHA256).Hash) {
    throw "The installed test program does not match the source."
  }
  if (Test-Path -LiteralPath (Join-Path $installRoot "unins000.exe")) {
    throw "Test mode created an uninstaller."
  }
  Assert-SnapshotEqual $before (Get-ProtectedSnapshot) "the isolated install test"
  $testResult = [ordered]@{
    FormalBranchCompiled = $true
    FormalManualDirPageShown = $true
    FormalAutoUpdateDirPageSkipped = $true
    OutsideInstallRejected = $true
    TemporaryInstallSucceeded = $true
    ProtectedStateUnchanged = $true
    NetworkAccessed = $false
  }
} finally {
  foreach ($entry in @(
    @{ Name = "STUDYCHECK_VERSION"; Value = $previousEnvironment.Version },
    @{ Name = "STUDYCHECK_INSTALLER_SOURCE_ROOT"; Value = $previousEnvironment.SourceRoot },
    @{ Name = "STUDYCHECK_INSTALLER_OUTPUT_ROOT"; Value = $previousEnvironment.OutputRoot },
    @{ Name = "STUDYCHECK_INSTALLER_TEST_MODE"; Value = $previousEnvironment.TestMode },
    @{ Name = "STUDYCHECK_INSTALLER_TEST_ROOT"; Value = $previousEnvironment.TestRoot }
  )) {
    if ($null -eq $entry.Value) {
      Remove-Item "Env:\$($entry.Name)" -ErrorAction SilentlyContinue
    } else {
      Set-Item "Env:\$($entry.Name)" $entry.Value
    }
  }
  Get-Process -ErrorAction SilentlyContinue | Where-Object {
    $_.StartTime -ge $testStarted -and $_.Path -and $_.Path.StartsWith($testRoot, [StringComparison]::OrdinalIgnoreCase)
  } | Stop-Process -Force -ErrorAction SilentlyContinue
  Remove-DirectoryIfOwned $testRoot
  if (Test-Path -LiteralPath $testBase) {
    $remaining = @([IO.Directory]::EnumerateFileSystemEntries($testBase))
    if ($remaining.Count -eq 0) {
      [IO.Directory]::Delete($testBase, $false)
    }
  }
}

Assert-SnapshotEqual $before (Get-ProtectedSnapshot) "test cleanup"
if (Test-Path -LiteralPath $testRoot) {
  throw "The test root was not cleaned: $testRoot"
}
$testResult.CleanupSucceeded = $true
$testResult.FormalBuildForcesProductionMode = $true
$testResult | ConvertTo-Json
