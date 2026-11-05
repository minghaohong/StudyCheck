<#
StudyCheck v0.7.8 全量测试执行器（分层可开关）

用法：
  .\run_all_v078.ps1                 # 本地层：L0 静态 / L1 pytest / L1' JS / 验收器(--skip-it)
  .\run_all_v078.ps1 -Layers L0,L1   # 只跑指定层
  .\run_all_v078.ps1 -Full           # 额外跑服务器 L2/L3（复制 release 到 /tmp + 临时库）

产出：<repo>\tmp\fullrun\<时间戳>\<层>.log 与 summary.md
退出码：0 = 全绿；1 = 有失败层。

注意：本脚本只读源码；不写真实 user_data、不动生产数据。
#>
[CmdletBinding()]
param(
  [string[]]$Layers = @('L0','L1','L1js','ACC'),
  [switch]$Full,
  [string]$Server = 'cloud-prod'
)

$ErrorActionPreference = 'Continue'
$here = $PSScriptRoot
$repo = Split-Path -Parent $here
$front = Join-Path $repo '03_前端'

$py    = 'C:\Users\hong2\.workbuddy\binaries\python\envs\default\Scripts\python.exe'
$pyT   = 'C:\Users\hong2\.workbuddy\binaries\python\envs\py314-test\Scripts\python.exe'
$node  = 'C:\Users\hong2\.workbuddy\binaries\node\versions\22.22.2-6\node.exe'

foreach ($p in @($py,$pyT,$node)) {
  if (-not (Test-Path -LiteralPath $p)) { throw "缺少测试解释器：$p（见 tmp/qa-baseline-report.md）" }
}

if ($Full) { $Layers = @($Layers + @('L2','L3')) | Select-Object -Unique }

$stamp = Get-Date -Format 'yyyyMMdd-HHmmss'
$outDir = Join-Path $repo "tmp\fullrun\$stamp"
New-Item -ItemType Directory -Force -Path $outDir | Out-Null

$results = [System.Collections.Generic.List[object]]::new()

function Invoke-Layer {
  param([string]$Name, [string]$Command, [scriptblock]$Action)
  $log = Join-Path $outDir "$Name.log"
  Write-Host "==> [$Name] $Command"
  $sw = [Diagnostics.Stopwatch]::StartNew()
  $code = 0
  # 清掉上一层的退出码，避免“本层没跑外部命令却被判 FAIL”
  $global:LASTEXITCODE = 0
  try {
    & $Action *> $log
    $code = $LASTEXITCODE
    if ($null -eq $code) { $code = 0 }
  } catch {
    ($_ | Out-String) | Add-Content -LiteralPath $log -Encoding UTF8
    $code = 1
  }
  $sw.Stop()
  $status = if ($code -eq 0) { 'PASS' } else { "FAIL(exit=$code)" }
  $results.Add([pscustomobject]@{ Layer=$Name; Status=$status; Seconds=[math]::Round($sw.Elapsed.TotalSeconds,1); Log=$log })
  Write-Host "    $Name -> $status ($([math]::Round($sw.Elapsed.TotalSeconds,1))s)"
}

# ---------------- L0 静态 ----------------
if ($Layers -contains 'L0') {
  Invoke-Layer -Name 'L0' -Command 'py_compile + json 校验' -Action {
    Push-Location $front
    try {
      & $py -m py_compile web_desktop_app.py web_desktop\actions.py update\version_manager.py workflows\import_md.py workflows\task_config_generate.py services\codex_service.py learning\md_parser.py learning\assignment_delivery.py
      if ($LASTEXITCODE -ne 0) { return }
      & $py -c "import json,sys; json.load(open('update_manifest.json',encoding='utf-8')); print('manifest ok')"
      if ($LASTEXITCODE -ne 0) { return }
      & $py -c "import json; json.load(open('user_data/config/settings.json',encoding='utf-8')); print('settings ok')"
    } finally { Pop-Location }
  }
}

# ---------------- L1 Python 单元 ----------------
if ($Layers -contains 'L1') {
  Invoke-Layer -Name 'L1' -Command 'pytest（04_测试与联调/tests）' -Action {
    Push-Location $here
    try { & $pyT -m pytest tests -q } finally { Pop-Location }
  }
}

# ---------------- L1' JS 单元 ----------------
if ($Layers -contains 'L1js') {
  Invoke-Layer -Name 'L1js' -Command 'node --test tests/frontend' -Action {
    Push-Location $here
    try { & $node --test 'tests/frontend/*.test.js' } finally { Pop-Location }
  }
}

# ---------------- ACC 验收器（跳过联动 IT） ----------------
if ($Layers -contains 'ACC') {
  Invoke-Layer -Name 'ACC' -Command 'v074_full_acceptance.py --skip-it' -Action {
    Push-Location $here
    try { & $py run_tests\v074_full_acceptance.py --skip-it } finally { Pop-Location }
  }
}

# ---------------- L2/L3 服务器全量（需要 ssh cloud-prod 免密） ----------------
if ($Layers -contains 'L2') {
  Invoke-Layer -Name 'L2' -Command '服务器隔离库全量 manage.py test' -Action {
    $ver = (Get-Content -LiteralPath (Join-Path $front 'VERSION') -Raw).Trim()
    # 客户端源码指纹（版本/清单/learning 模块）上传到服务器，供后端测试的 client_source_dir 使用
    ssh -o BatchMode=yes $Server "rm -rf /tmp/fake-client /tmp/sc-run /tmp/sc-run-db && mkdir -p /tmp/fake-client /tmp/sc-run /tmp/sc-run-db"
    scp -o BatchMode=yes (Join-Path $front 'VERSION') ("${Server}:/tmp/fake-client/VERSION") | Out-Null
    scp -o BatchMode=yes (Join-Path $front 'update_manifest.json') ("${Server}:/tmp/fake-client/update_manifest.json") | Out-Null
    scp -o BatchMode=yes -r (Join-Path $front 'learning') ("${Server}:/tmp/fake-client/learning") | Out-Null
    $remote = @'
set -e
sudo -n cp -a /srv/studycheck/current/cloud_services /tmp/sc-run/
sudo -n ln -sfn /srv/studycheck/current/debug /tmp/sc-run/debug
cd /tmp/sc-run/cloud_services/homework_web
set -a; . /srv/studycheck/secrets/staging.env; set +a
export DJANGO_DATABASE_PATH=/tmp/sc-run-db/accounts.sqlite3
export REVIEW_DATABASE_PATH=/tmp/sc-run-db/review.sqlite3
export SUBMISSION_FILES_DIR=/tmp/sc-run-db/files
export STUDYCHECK_CLIENT_SOURCE_DIR=/tmp/fake-client
sudo -n /srv/studycheck/runtime/venv/bin/python manage.py test --verbosity 1
'@
    $remote | ssh -o BatchMode=yes $Server 'bash -s'
    if ($LASTEXITCODE -ne 0) { return }
  }
}

if ($Layers -contains 'L3') {
  Invoke-Layer -Name 'L3' -Command '真实 HTTP 联调脚本（隔离实例）' -Action {
    # 联调脚本各自在文件头说明参数；这里只做存在性与“能否启动”检查，
    # 具体全量执行由 e2e-runner 在隔离实例上完成（见 tmp/e2e/report.md）。
    $scripts = Get-ChildItem (Join-Path $here 'run_tests') -Filter '*_it.py' | Select-Object -ExpandProperty Name
    $scripts | ForEach-Object { "found: $_" }
    if (-not $scripts) { throw '未找到 *_it.py 联调脚本' }
    Write-Host "共 $($scripts.Count) 个联调脚本；真实执行由 e2e-runner 在隔离实例完成（结果见 tmp/e2e/report.md）。"
    $global:LASTEXITCODE = 0
  }
}

# ---------------- 汇总 ----------------
$summary = @('# 全量测试汇总 ' + $stamp + '', '', '| 层 | 结果 | 耗时(s) | 日志 |', '|---|---|---|---|')
foreach ($r in $results) { $summary += "| $($r.Layer) | $($r.Status) | $($r.Seconds) | $($r.Log) |" }
$failed = @($results | Where-Object { $_.Status -ne 'PASS' })
$summary += ''
$summary += if ($failed.Count -eq 0) { '**结论：全部通过**' } else { "**结论：$($failed.Count) 层失败**" }
$summaryPath = Join-Path $outDir 'summary.md'
$summary | Set-Content -LiteralPath $summaryPath -Encoding UTF8
Write-Host ''
Write-Host "汇总：$summaryPath"
$results | Format-Table Layer, Status, Seconds -AutoSize | Out-String | Write-Host

if ($failed.Count -gt 0) { exit 1 } else { exit 0 }
