# SC-41-4 独立 md-check workflow 证据（本地验证）

- 采集时间：2026-12-01 20:50:39–20:50:48（MING 本机，CST；UTC 12:50:39–12:50:48）
- 仓库：`D:\Dev\StudyCheck`；分支 `release/0.13.0`；HEAD `b423cca`（验证前后一致，`git rev-parse HEAD`）
- 工作根：`D:\Dev\StudyCheck\源码工作区\v0714-independent-20261024`
- Python：`D:\Dev\StudyCheck\.venv-studycheck\Scripts\python.exe`（Python 3.14.10）；YAML 解析用系统 `py -3.14`（PyYAML 6.0.3；venv 内无 yaml 模块）
- 原始日志：`D:\Dev\StudyCheck\tmp\sc41-4-md-check\`（每段一个 `.out.log` / `.err.log`，另有 `summary.txt`、`STATUS.txt`、`exitcode.txt`、`precon.log`）
- 模式：沿用 `docs/evidence/SC-03/local-ci-rerun-20261201.md` 的 05a/05b/05c 三段

## 1. 做了什么

- 读主 `.github/workflows/ci.yml`：scp 回 VM 全文核对。md-check 作业为 ci.yml 第 112–169 行（共 58 行），三段命令逐字摘出，未改写。
- 新文件 `D:\Dev\StudyCheck\.github\workflows\md-check.yml`：头部注释（来历 / 为什么独立 / 触发条件 / 状态）+ `name: MD Check` + `on:` + `permissions: contents: read` + `jobs:`；`jobs.md-check` 整段与 ci.yml 第 112–169 行逐字节一致（VM 生成脚本 assert + MING 侧 sha256 比对，见第 6 节）。
- 主 ci.yml 一个字符没动（见第 6 节）；不提交、不建 PR、不动生产服务与数据库、不生成/停用令牌。

## 2. 触发条件（md-check.yml 的 `on:`）

```yaml
on:
  push:
    branches: [main]
    paths:
      - '**/*.md'
      - 'docs/**'
      - '.github/workflows/md-check.yml'
  pull_request:
    branches: [main]
    paths:
      - '**/*.md'
      - 'docs/**'
      - '.github/workflows/md-check.yml'
  workflow_dispatch:
```

- 只对 MD 相关改动触发：任意 `.md` 文件、或 `docs/` 下任意文件、或本 workflow 文件自身；其余改动不触发本 workflow。
- 刻意不写在主 ci.yml 的 `on.push` 里加 paths（那会连带门禁其余 3 作业），也不用作业级 `if:` 方案——主控定案：独立 workflow 文件。
- 注：`paths` 里含本文件自身是常规做法，改 workflow 本身也会触发一次自检。

## 3. 前置检查（与 ci.yml 的 md-check 步骤内守卫一致）

- 命令：`Test-Path` 逐项（工作根下 skill / CLI，仓根下正向样例 / 负向样例 / fixture / md-check.yml）
- 结果（`precon.log`，全部 True）：

```text
skill: True
cli: True
positive: True
negative: True
fixture: True
md-check.yml: True
```

- 对应路径：
  - skill：`源码工作区/v0714-independent-20261024/skills/video-study-md-builder/SKILL.md`
  - CLI：`源码工作区/v0714-independent-20261024/tools/verify/check_episode_md.py`
  - 正向样例：`docs/evidence/SC-42/generated_10ep`
  - 负向样例：`docs/evidence/SC-41/negative_wrong_link.md`
  - fixture：`docs/evidence/SC-41/remote-fixture.json`

## 4. YAML 解析

- 命令：`py -3.14 tmp/sc41-4-md-check/yaml_check.py D:\Dev\StudyCheck\.github\workflows\md-check.yml`
- 退出码：**0**（`01-yaml exit=0`，耗时 1 秒）
- 完整原始输出（`01-yaml.out.log`）：

```text
YAML parse OK: D:\Dev\StudyCheck\.github\workflows\md-check.yml
top keys: [True, 'jobs', 'name', 'permissions']
push branches: ['main']
push paths: ['**/*.md', 'docs/**', '.github/workflows/md-check.yml']
pull_request branches: ['main']
pull_request paths: ['**/*.md', 'docs/**', '.github/workflows/md-check.yml']
workflow_dispatch present: True
permissions: {'contents': 'read'}
jobs: ['md-check']
job name: MD 体检（SC-41 / SC-42 真门禁）
runs-on: windows-latest timeout-minutes: 20
steps: 3
step0: actions/checkout@v4
step1: actions/setup-python@v5 python 3.14
step2 name: MD 体检（skill + CLI 必备，正反向样例真跑）
step2 shell: pwsh
step2 working-directory: 源码工作区/v0714-independent-20261024
FOUND python $cli $positive --strict
FOUND python $cli $positive --verify-remote --remote-fixture $fixture --strict
FOUND python $cli $negative --verify-remote --remote-fixture $fixture
```

- 说明：`top keys` 里的 `True` 是 PyYAML 1.1 把裸 `on:` 读成布尔 True 的老毛病，主 ci.yml 同样写法，GitHub Actions 侧正常解析；校验脚本用 `doc.get(True, doc.get('on'))` 取回，未改文件。VM 侧 PyYAML 6.0.1 交叉复核同样通过。

## 5. 本地复跑 05a/05b/05c

工作目录均为 `源码工作区\v0714-independent-20261024`，Python 均为 venv 的 `python.exe`（3.14.10）。

### 5a. 正向样例（严格体检）

- 命令：`python tools\verify\check_episode_md.py D:\Dev\StudyCheck\docs\evidence\SC-42\generated_10ep --strict`
- 退出码：**0**（耗时 1 秒）
- 完整原始输出（`05a-positive-strict.out.log`，stderr 为空）：

```text
[通过] 26-E2E-001_SC42正向样例_逐集个人作业.md：10 集，ERROR 0，WARN 0

合计：1 份，ERROR 0，WARN 0
```

### 5b. 正向样例（远端核对，固定 fixture）

- 命令：`python tools\verify\check_episode_md.py D:\Dev\StudyCheck\docs\evidence\SC-42\generated_10ep --verify-remote --remote-fixture D:\Dev\StudyCheck\docs\evidence\SC-41\remote-fixture.json --strict`
- 退出码：**0**（耗时 1 秒）
- 完整原始输出（`05b-positive-remote.out.log`，stderr 为空）：

```text
[远端校验] 缓存 D:\Dev\StudyCheck\源码工作区\v0714-independent-20261024\tools\verify\.cache；fixture D:\Dev\StudyCheck\docs\evidence\SC-41\remote-fixture.json；模式 fixture
[通过] 26-E2E-001_SC42正向样例_逐集个人作业.md：10 集，ERROR 0，WARN 0

合计：1 份，ERROR 0，WARN 0
[出稿校验] 远端校验通过，允许出稿
```

- 说明：fixture 模式，不依赖外网，与 ci.yml 注释一致。

### 5c. 负向样例（P008/P035 错链，必须报红）

- 命令：`python tools\verify\check_episode_md.py D:\Dev\StudyCheck\docs\evidence\SC-41\negative_wrong_link.md --verify-remote --remote-fixture D:\Dev\StudyCheck\docs\evidence\SC-41\remote-fixture.json`
- 退出码：**1**（预期：负向报红即为体检通过，耗时 1 秒）
- 完整原始输出（`05c-negative.out.log`，stderr 为空）：

```text
[远端校验] 缓存 D:\Dev\StudyCheck\源码工作区\v0714-independent-20261024\tools\verify\.cache；fixture D:\Dev\StudyCheck\docs\evidence\SC-41\remote-fixture.json；模式 fixture
[失败] negative_wrong_link.md：11 集，ERROR 2，WARN 1
    ✗ P008 远端时长偏差超过 ±2s：本地 953s vs 远端 732s（fixture）
    ✗ P035 远端时长偏差超过 ±2s：本地 732s vs 远端 262s（fixture）
    ! BV1tDsgzxECr 集号不连续，缺 11、12、13、14、15、16、17、18、19、20（续学包按已完成集跳号属正常；整本课程包出现则说明漏集）

合计：1 份，ERROR 2，WARN 1
[出稿拦截] 远端校验未通过 2 项，禁止出稿（EXIT=1）
```

## 6. 主 ci.yml 未动证明 + 新文件落盘核对

- 验证前拉回的 ci.yml（2026-12-01 12:44 UTC scp）：sha256 `6276a6a123d680a4e0a4769e47f4c7858fcdd7df85930e50cc2fa2f02c7f2d07`
- 验证时 MING 侧 `Get-FileHash`（summary.txt）：ci.yml sha256 `6276A6A123D680A4E0A4769E47F4C7858FCDD7DF85930E50CC2FA2F02C7F2D07`——大小写外完全一致。
- `git status --porcelain -- .github/workflows/`（`00-wfstatus.out.log`）：

```text
 M .github/workflows/ci.yml
?? .github/workflows/md-check.yml
```

- ` M ci.yml` 是任务开始前就已有的修改（与本次无关，本次未碰）；`?? md-check.yml` 是本次新增的唯一文件。
- md-check.yml 落盘核对：VM 生成文件 sha256 `f94a73e344f13bc18c0688f9dfeee4c90bff4b987202ba454d7e3c4bcec8d554`；MING 侧 `Get-FileHash` 为 `F94A73E344F13BC18C0688F9DFEEE4C90BFF4B987202BA454D7E3C4BCEC8D554`——一致；且其 `jobs.md-check` 58 行与 ci.yml 第 112–169 行逐字节一致（生成脚本 assert 通过）。

## 7. 验证脚本两轮失败与修复（诚实记录，本证据只认第 3 轮）

- 第 1 轮：WMI 脱离会话拉起后，脚本在首个 `Start-Process git` 处抛错、无 try/catch 兜底、无 STATUS 落盘——作废。原因：WMI 会话环境与 SSH 会话不同，裸 `git` 解析不可靠。
- 第 2 轮：加了兜底但仍全段 exit=-1，另前置检查逻辑写反。原因有二：函数参数名 `$Args` 与 PowerShell 自动变量冲突，`Start-Process -ArgumentList $Args` 拿到 Null 而抛错；`($pre -notmatch "False").Count -eq 0` 逻辑写反——作废。
- 第 3 轮：参数改名 `$ArgList`、前置逻辑改为 `($pre -match "False").Count -eq 0`、git/py 先解析绝对路径；结果 `STATUS.txt` 为 `ALL EXPECTED`，`exitcode.txt` 为 `0`（summary.txt 全文见原始日志目录）。

## 8. 结论

- 本地验证：YAML 解析通过（退出码 0）；05a 退出码 0（ERROR 0，WARN 0）；05b 退出码 0（远端校验通过，fixture 模式）；05c 退出码 1（预期报红，ERROR 2：P008 / P035，WARN 1）。
- **SC-41-4 仍 BLOCKED**：还缺 GitHub Actions 首跑 remote 真跑验证（属提交令的项，等提交后做）。本地结果不翻转为整门禁 PASS。
