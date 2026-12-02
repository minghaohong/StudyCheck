# StudyCheck

[![CI](https://github.com/{{CI_BADGE_ORG}}/{{CI_BADGE_REPO}}/actions/workflows/ci.yml/badge.svg)](https://github.com/{{CI_BADGE_ORG}}/{{CI_BADGE_REPO}}/actions/workflows/ci.yml)
<!-- 占位：{{CI_BADGE_ORG}}/{{CI_BADGE_REPO}} 尚未确定——配置 remote 后替换为真实 org/repo；仓库当前无 remote、GitHub Actions 未真实跑过，徽章目前不代表通过状态。 -->

> ## 🤖 如果你是 AI，请先读 [`AI_TAKEOVER_HANDOVER.md`](AI_TAKEOVER_HANDOVER.md)
> **这是 0.13.0 本轮任务的唯一最新接管入口**（2026-12-01 08:20，结论 NOT READY），
> 内含 8 条门禁、24 卡权威状态、唯一待修故障、命令速查、Muse/agent 协作协议与本对话全套长文本索引。
> 下方 `HANDOVER.md` / `PROJECT_STATE.md` 是 11-09 / 11-20 的历史基线，**不能**用于判断当前发版状态。
> 本项目属于 `D:\Dev` 统一开发项目本地库，库级协议见 [`D:\Dev\AI_HANDOVER_PROTOCOL.md`](../AI_HANDOVER_PROTOCOL.md)。
> 本 README 只是项目介绍，不含接手所需的状态信息。

学习/作业管理平台。学生端桌面客户端 + 教师后台 + 学生业务 API 三部分组成。

- 线上入口：<https://xn--0trse316ksta.top/>
- 教师后台：<https://xn--0trse316ksta.top/teacher/>
- 更新通道：<https://xn--0trse316ksta.top/updates/update_manifest.json>
- GitHub：<https://github.com/minghaohong/StudyCheck>

---

## 这是什么

一句话：**学生交作业 / 看视频 / 自查、老师看进度和报表的学习管理平台**。

代码分三块：

| 部分 | 在哪 | 干什么 |
|---|---|---|
| 学生端桌面客户端 | `源码工作区/v0714-independent-20261024/03_前端` | 下载课程视频、逐集答题、本地自查、自动更新 |
| 教师后台 | `源码工作区/v0714-independent-20261024/02_后端/homework_web` | Django：班级/学生/进度/报表/遥测 |
| 学生业务 API | `源码工作区/v0714-independent-20261024/02_后端/receiver` | 承接客户端上报与提交 |

## 怎么跑起来

**前置只有一个**：Windows 10/11 + Python 3.10 以上（推荐 **3.14**，与 CI 一致）。
装 Python 时务必勾选 **Add python.exe to PATH**。

在本文件所在目录（仓库根）打开 PowerShell，跑这一条：

```powershell
powershell -ExecutionPolicy Bypass -File .\scripts\bootstrap.ps1
```

它依次做四件事：建虚拟环境 `.venv-studycheck` → 按 `requirements-lock.txt` 装依赖
（版本与 CI 逐条对齐，不碰系统 Python）→ 自检 Django / pytest / 每个第三方包能否 import
→ 打印下一步命令。首次约 5 分钟，取决于网速。

这个脚本**不建任何目录联接、不建任何符号链接**（D06 决策：Windows 上要管理员权限、
会被杀软拦、OneDrive 下会崩、卸载还留残留）。全部东西都在 `.venv-studycheck\` 一个目录里，
删掉它就等于卸载干净；环境跑坏了加 `-Recreate` 重建。

遇到问题：

| 现象 | 处理 |
|---|---|
| 装依赖卡住 / 超时 | 换国内源：`.\.venv-studycheck\Scripts\python.exe -m pip install -r requirements-lock.txt -i https://pypi.tuna.tsinghua.edu.cn/simple` |
| 报找不到 Python | 重装 Python 3.10+ 并勾 Add to PATH，或 `-Python "C:\Python314\python.exe"` |
| 要用浏览器自动化（Playwright） | `.\.venv-studycheck\Scripts\python.exe -m playwright install chromium`；日常开发和跑测试**不需要** |
| Python 版本太旧 | 脚本会直接拒绝：需要 3.10+，建议 3.14 |

## 怎么验证装对了

用**虚拟环境里的解释器**（不是系统 Python）跑学生端测试：

```powershell
.\.venv-studycheck\Scripts\python.exe -m pytest 03_前端/tests -q
```

**期望**：正常收集用例，末尾出现 `passed`，没有 `ModuleNotFoundError` / `ImportError`。
少数用例依赖仓库外的「续学 MD 母本」，缺样本时会被 `skipped` 而不是报错——那是正常的。

再验后端（Django）能不能起来：

```powershell
cd 源码工作区\v0714-independent-20261024\02_后端\homework_web
$env:DJANGO_SECRET_KEY = "local-dev-only-dummy-key-not-for-production"
$env:DJANGO_DEBUG = "false"
..\..\..\..\.venv-studycheck\Scripts\python.exe manage.py check
```

**期望**：`System check identified no issues (0 silenced).`

### 两个可选环境变量

代码里不再写死盘符，需要外部样本/目录时用环境变量指过去：

| 变量 | 作用 | 不设的后果 |
|---|---|---|
| `STUDYCHECK_MD_LIB` | 指向「续学 MD 母本」目录（`...\20261105_01_可发放续学MD`） | 相关用例 `skipped` |
| `STUDYCHECK_CLIENT_DIR` | 覆盖学生端根目录（默认按脚本位置推断） | 按脚本自身位置推断，一般不用设 |

---

## 本地复现 CI

CI 定义在 `.github/workflows/ci.yml`（4 个作业，`windows-latest` + Python 3.14，单作业超时 20 分钟）。
仓库当前无 remote，GitHub Actions 还没真实跑过，所以下面这些命令是在本机把 CI 的每一步原样跑一遍的等价做法。

> **Gate 1 最终判定以 remote Actions 为准，本地全绿 ≠ remote Actions。**
> 本地跑通只证明“这套命令在本机能过”，不能代替 Actions 在远端跑出的结果；PR 合并门禁、单次 ≤ 20 分钟等判定，都要等 remote Actions 真实运行后才算数。

### 前置

- Python **3.14**（与 CI 一致；本机用仓库根的 `.venv-studycheck`，Python 3.14.10）。
- 依赖：首次跑先执行 `powershell -ExecutionPolicy Bypass -File .\scripts\bootstrap.ps1`（约 5 分钟），
  它按 `requirements-lock.txt` 装依赖；锁文件未到之前（待 SC-45），CI 安装步骤先用
  `源码工作区/v0714-independent-20261024/02_后端/homework_web/requirements.txt` + `pytest` 兜底。
- 以下命令都在仓库根 `D:\Dev\StudyCheck` 下的相对工作目录里跑；`python` 一律指
  `D:\Dev\StudyCheck\.venv-studycheck\Scripts\python.exe`。

### 逐作业对照表

| CI 作业（ci.yml） | 本地命令 | 工作目录 | 环境变量来源 | 预计耗时* |
|---|---|---|---|---|
| `backend-tests`：后端测试 | `python manage.py test dashboard` | `源码工作区\v0714-independent-20261024\02_后端\homework_web` | 见下表（测试专用假密钥 + 临时库路径） | 约 159 秒 |
| `frontend-tests`：学生端测试 | `python -m pytest 03_前端\tests -q` | `源码工作区\v0714-independent-20261024` | 同上 | 约 10 秒 |
| `frontend-tests`：联调测试 | `python -m pytest 04_测试与联调\tests -q` | `源码工作区\v0714-independent-20261024` | 同上 | 约 257 秒 |
| `version-consistency`：版本一致性 | `python tools\release\make_manifest.py --check-only` | `源码工作区\v0714-independent-20261024` | 无 | 约 0.3 秒 |
| `md-check`：MD 体检（SC-41/SC-42） | `python tools\verify\check_episode_md.py <样例路径> --strict`（正向）+ `--verify-remote --remote-fixture <fixture>`（远端核对）+ 负向样例（必须报红） | `源码工作区\v0714-independent-20261024` | 无 | 合计约 0.5 秒 |

\* 预计耗时为 2026-12-01 本机实测（`docs/evidence/SC-03/local-ci-rerun-20261201.md`）：
后端 158.9 秒（518 passed）、学生端 10.1 秒（328 passed）、联调 257.0 秒（987 passed、11 skipped）、
版本一致性 0.3 秒、MD 体检三段 0.1 + 0.1 + 0.2 秒；四作业测试合计约 7 分钟（不含首次装依赖）。
注意：本地复跑的后端命令是 `manage.py test dashboard telemetry -v 1`（比 CI 多含 `telemetry`），结果 518 passed。

### 后端 / 前端作业的环境变量

| 变量 | CI 里的值 | 本地等价来源 |
|---|---|---|
| `DJANGO_SECRET_KEY` | `ci-test-only-dummy-secret-key-not-for-production-…`（测试专用假密钥） | 同值即可，**绝非生产密钥**；本地也可设任意本地假密钥 |
| `DJANGO_DEBUG` | `false` | 同值 |
| `DJANGO_DATABASE_PATH` | `${{ runner.temp }}/m3_ci_accounts.sqlite3` | 系统临时目录下的同名文件（测试不碰仓库真实库文件） |
| `REVIEW_DATABASE_PATH` | `${{ runner.temp }}/m3_ci_review_results.sqlite3` | 同上 |

本地在 PowerShell 里设：

```powershell
$env:DJANGO_SECRET_KEY = "ci-test-only-dummy-secret-key-not-for-production-0123456789abcdef0123456789"
$env:DJANGO_DEBUG = "false"
$env:DJANGO_DATABASE_PATH = "$env:TEMP\m3_ci_accounts.sqlite3"
$env:REVIEW_DATABASE_PATH = "$env:TEMP\m3_ci_review_results.sqlite3"
```

### MD 体检（md-check）本地命令明细

ci.yml 里这一步是 PowerShell 脚本，先探测 skill 与 CLI 是否齐全，再跑三段体检；
本地等价命令（工作目录均为 `源码工作区\v0714-independent-20261024`）：

```powershell
# 1. 正向样例：skill 生成的 10 集 MD，严格体检（须 0 ERROR，退出码 0）
python tools\verify\check_episode_md.py D:\Dev\StudyCheck\docs\evidence\SC-42\generated_10ep --strict

# 2. 正向样例：远端分 P 核对（固定 fixture，CI 不依赖外网；须通过，退出码 0）
python tools\verify\check_episode_md.py D:\Dev\StudyCheck\docs\evidence\SC-42\generated_10ep --verify-remote --remote-fixture D:\Dev\StudyCheck\docs\evidence\SC-41\remote-fixture.json --strict

# 3. 负向样例：P008/P035 错链必须报红（退出码 1 是预期结果，报红即通过）
python tools\verify\check_episode_md.py D:\Dev\StudyCheck\docs\evidence\SC-41\negative_wrong_link.md --verify-remote --remote-fixture D:\Dev\StudyCheck\docs\evidence\SC-41\remote-fixture.json
```

前置检查（缺任一即红，不跳过）：主干 `skills/video-study-md-builder/SKILL.md`、
`tools/verify/check_episode_md.py`、正向样例 `docs/evidence/SC-42/generated_10ep`、
负向样例 `docs/evidence/SC-41/negative_wrong_link.md`、fixture `docs/evidence/SC-41/remote-fixture.json`
必须都存在。

### 与 CI 不等价的部分

- `actions/checkout` / `actions/setup-python`：CI 在全新 runner 上检出代码、装 Python 3.14；
  本地复现时用的是已有工作区 + `.venv-studycheck`，**不等价**——工作区脏文件、本地已装包都可能掩盖 CI 里会暴露的问题。
- 本地多跑的 `gitleaks`（104 commits 扫描，4.7 秒）是本地补充检查，**不在 ci.yml 里**，不计入 CI 等价范围。
- 徽章状态、PR 红绿、分支保护（PR + 1 人审批 + CI 通过）都只能在 remote 建好、Actions 真跑后验证，本地无法复现。

---

## 新接手？从这里开始

按顺序读这四份，20 分钟能搞清全部现状：

| 顺序 | 文件 | 看什么 |
|---|---|---|
| 1 | `AGENTS.md` | 铁律、目录职责、多个 AI 工具怎么分工不打架 |
| 2 | `PROJECT_STATE.md` | 当前版本、线上状态、未完成项、历史副本在哪 |
| 3 | `CHANGELOG.md` | 最近谁改了什么（防止撞车） |
| 4 | `CLAUDE.md` | 具体操作约定、常用命令 |

**然后**：`git status` 确认工作区干净，再动手。

---

## 目录结构

```
D:\Dev\StudyCheck\
├─ AGENTS.md / PROJECT_STATE.md / CHANGELOG.md / CLAUDE.md   交接体系
├─ .gitignore                                                  排除 24.6GB 产物 + _archive
├─ 文件库\                   ← 散落文件汇集区（安装包/课程/续学/历史版本/交接文档，不入库）
└─ 源码工作区\
   └─ v0714-independent-20261024\        ← 当前主工作区
      ├─ 01_处理过程\                     各版本说明、测试报告、根因分析
      ├─ 02_后端\                         Django 教师后台 + receiver（学生 API）
      ├─ 03_前端\                         学生端客户端源码 + 安装器
      ├─ 04_测试与联调\                   联调脚本与测试记录
      ├─ 05_产物清单\ 05_文档\
      ├─ 06_运维\                         上线、回滚、服务器运维
      ├─ 07_其它\
      └─ 00_*.md                          历次交接文档（START_HERE 系列）
```

> `源码工作区/` 下另有几个历史工作区（`audit-v26`、`incoming-theme-preview` 等），
> 都是旧快照，**已在 .gitignore 中排除，不要在那边改代码**。

---

## 技术栈

| 部分 | 技术 |
|---|---|
| 学生端 | Python + WebView（`03_前端/web_ui_probe`、`services`、`learning`、`storage`、`update`） |
| 教师后台 | Django（`02_后端/homework_web`） |
| 学生 API | Python HTTP 服务（`02_后端/receiver`） |
| 安装器 | Inno Setup（`03_前端/installer/StudyCheck.iss`） |
| 打包 | `03_前端/build_exe.ps1`、`build_installer.ps1` |

---

## 常用命令

```powershell
# 后端自检
cd 源码工作区\v0714-independent-20261024\02_后端\homework_web
python manage.py check

# 前端打包
cd 源码工作区\v0714-independent-20261024\03_前端
.\build_exe.ps1
.\build_installer.ps1

# 查看版本
Get-Content 源码工作区\v0714-independent-20261024\03_前端\VERSION
```

> 构建产物统一输出到 `05_产物清单/`，不要放桌面或用户目录。

---

## 提交规范

```
fix: 修复下载后视频定位失效
feat: 教师端增加分组筛选
refactor: 拆分 student_flow 模块
docs: 补充 v0.9.21 版本说明
chore: 更新构建脚本
```

**每次提交前必须更新 `CHANGELOG.md`**，否则视为未完成。

---

## 环境说明

- 本仓库根目录 `D:\Dev\StudyCheck` 通过目录联接（junction）挂在
  `C:\Users\hong2\Documents\ChatGPT\学习实验平台开发\`，两条路径指向同一份数据。
- **改代码走 `D:\Dev\StudyCheck`**，不要从 C 盘联接路径进（避免 Git 认错工作区）。
- 存储架构详见 `D:\Archive\STORAGE_MAP.md`。
