#requires -Version 5.1
<#
.SYNOPSIS
    一条命令装好 StudyCheck 的 Python 环境（建虚拟环境 -> 按锁文件装依赖 -> 自检）。

.DESCRIPTION
    干净机器上只需要这一条命令：

        powershell -ExecutionPolicy Bypass -File .\scripts\bootstrap.ps1

    它做四件事：
      1. 找一个可用的 Python 3（3.10 及以上；CI 用 3.14）；
      2. 在仓库根目录建虚拟环境 .venv-studycheck（已存在就复用，不重建）；
      3. 用 requirements-lock.txt 装依赖（版本与 CI 一致，不装到系统 Python）；
      4. 自检：Django 版本、pytest 版本、以及学生端/后端用到的第三方包能否 import。

    脚本只用 .venv-studycheck 目录承载环境，不创建任何目录联接、不建任何
    符号链接（D06 决策：Windows 上需要管理员权限、会被杀软拦、OneDrive 下会崩、
    卸载后留残留）。如果 .venv-studycheck 坏了，加 -Recreate 重建即可。

.PARAMETER Python
    指定用来建虚拟环境的解释器，例如 -Python "C:\Python314\python.exe"。
    不传就按 py -3 -> python -> python3 依次尝试。

.PARAMETER Recreate
    先删掉现有 .venv-studycheck 再重建。只在环境坏死时用。

.EXAMPLE
    powershell -ExecutionPolicy Bypass -File .\scripts\bootstrap.ps1

.EXAMPLE
    powershell -ExecutionPolicy Bypass -File .\scripts\bootstrap.ps1 -Recreate
#>
[CmdletBinding()]
param(
    [string]$Python = '',
    [switch]$Recreate
)

$ErrorActionPreference = 'Stop'

$RepoRoot    = Split-Path -Parent $PSScriptRoot
$VenvRoot    = Join-Path $RepoRoot '.venv-studycheck'
$VenvPython  = Join-Path $VenvRoot 'Scripts\python.exe'
$LockFile    = Join-Path $RepoRoot 'requirements-lock.txt'

function Write-Step([string]$Message) { Write-Host "==> $Message" -ForegroundColor Cyan }
function Write-Ok([string]$Message)   { Write-Host "[ok]  $Message" -ForegroundColor Green }
function Stop-Bootstrap([string]$Message) {
    Write-Host "[失败] $Message" -ForegroundColor Red
    exit 1
}

Write-Step "StudyCheck 环境安装"
Write-Host "    仓库：$RepoRoot"

if (-not (Test-Path -LiteralPath $LockFile)) {
    Stop-Bootstrap "找不到锁文件 $LockFile。请确认是在仓库根目录执行的脚本。"
}

# ------------------------------------------------------------------ 1. 找 Python
if ($Python) {
    $PyExe  = $Python
    $PyArgs = @()
    if (-not (Test-Path -LiteralPath $PyExe)) {
        Stop-Bootstrap "-Python 指定的解释器不存在：$PyExe"
    }
} else {
    $PyExe  = ''
    $PyArgs = @()
    foreach ($candidate in @(
        @{ Exe = 'py';      Args = @('-3') },
        @{ Exe = 'python';  Args = @() },
        @{ Exe = 'python3'; Args = @() }
    )) {
        if (-not (Get-Command $candidate.Exe -ErrorAction SilentlyContinue)) { continue }
        & $candidate.Exe @($candidate.Args) -c "import sys" 2>$null
        if ($LASTEXITCODE -eq 0) {
            $PyExe  = $candidate.Exe
            $PyArgs = $candidate.Args
            break
        }
    }
    if (-not $PyExe) {
        Stop-Bootstrap "找不到可用的 Python。请先装 Python 3.10+（勾选 Add to PATH），或加 -Python <解释器路径>。"
    }
}

$PyVersion = (& $PyExe @PyArgs -c "import sys; print('%d.%d' % sys.version_info[:2])").Trim()
if ($LASTEXITCODE -ne 0 -or -not $PyVersion) {
    Stop-Bootstrap "调用 $PyExe 失败，无法确定 Python 版本。"
}
Write-Ok "基础解释器：$PyExe $($PyArgs -join ' ') -> Python $PyVersion"

$parts = $PyVersion.Split('.')
if ([int]$parts[0] -ne 3 -or [int]$parts[1] -lt 10) {
    Stop-Bootstrap "需要 Python 3.10 及以上（当前 $PyVersion）。CI 用 3.14，建议装 3.14。"
}

# -------------------------------------------------------------- 2. 建虚拟环境
if ($Recreate -and (Test-Path -LiteralPath $VenvRoot)) {
    Write-Step "按 -Recreate 删除旧环境 $VenvRoot"
    Remove-Item -LiteralPath $VenvRoot -Recurse -Force
}

if (Test-Path -LiteralPath $VenvPython) {
    Write-Ok "复用已有虚拟环境：$VenvRoot"
} else {
    Write-Step "创建虚拟环境：$VenvRoot"
    & $PyExe @PyArgs -m venv $VenvRoot
    if ($LASTEXITCODE -ne 0 -or -not (Test-Path -LiteralPath $VenvPython)) {
        Stop-Bootstrap "创建虚拟环境失败（$VenvRoot）。"
    }
    Write-Ok "虚拟环境已创建"
}

# ---------------------------------------------------------------- 3. 装依赖
Write-Step "升级 pip"
& $VenvPython -m pip install --upgrade pip --disable-pip-version-check
if ($LASTEXITCODE -ne 0) { Stop-Bootstrap "升级 pip 失败。" }

Write-Step "按 requirements-lock.txt 安装依赖（首次约 3~8 分钟，取决于网速）"
& $VenvPython -m pip install -r $LockFile --disable-pip-version-check
if ($LASTEXITCODE -ne 0) {
    Stop-Bootstrap "安装依赖失败。配个国内镜像重试：$VenvPython -m pip install -r requirements-lock.txt -i https://pypi.tuna.tsinghua.edu.cn/simple"
}
Write-Ok "依赖安装完成"

# ---------------------------------------------------------------- 4. 自检
Write-Step "自检"

$djangoVersion = (& $VenvPython -c "import django; print(django.get_version())").Trim()
if ($LASTEXITCODE -ne 0 -or -not $djangoVersion) { Stop-Bootstrap "import django 失败。" }
Write-Ok "Django $djangoVersion"

$pytestVersion = (& $VenvPython -m pytest --version).Trim()
if ($LASTEXITCODE -ne 0 -or -not $pytestVersion) { Stop-Bootstrap "pytest 不可用。" }
Write-Ok $pytestVersion

$importCheck = @'
import importlib, sys
mods = [
    "django", "openpyxl", "openai",
    "webview", "yt_dlp", "playwright", "requests",
    "PIL", "cryptography", "pypdf", "websocket", "imageio_ffmpeg",
    "pytest",
]
bad = []
for name in mods:
    try:
        importlib.import_module(name)
    except Exception as exc:
        bad.append("%s (%s: %s)" % (name, type(exc).__name__, exc))
if bad:
    print("FAIL: " + "; ".join(bad))
    sys.exit(1)
print("OK: %d 个第三方包均可 import" % len(mods))
'@

& $VenvPython -c $importCheck
if ($LASTEXITCODE -ne 0) {
    Stop-Bootstrap "有依赖装上了但 import 不进来，多半是位数或 Python 版本不匹配，试 -Recreate。"
}
Write-Ok "依赖 import 全部通过"

# ---------------------------------------------------------------- 5. 下一步
Write-Host ""
Write-Host "环境就绪。用这个虚拟环境的解释器跑测试：" -ForegroundColor Cyan
Write-Host "    .\.venv-studycheck\Scripts\python.exe -m pytest 03_前端/tests -q" -ForegroundColor White
Write-Host "    .\.venv-studycheck\Scripts\python.exe -m pytest 04_测试与联调/tests -q" -ForegroundColor White
Write-Host ""
Write-Host "后端（Django）自检需要先给测试用的环境变量，见 README『怎么验证装对了』。" -ForegroundColor Gray
exit 0
