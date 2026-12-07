# PROJECT_STATE.md — 当前状态

> **开工必读。** 这里写的是"事实"，不是"计划"。核实不了的一律标 `待核实`。
> 最后更新：2026-12-07（Muse：0.15.0 第二批 A+C 落盘）

> 2026-12-07 增量状态（0.15.0 第二批落盘，本条为最新）：
> A 轨 + C 轨已落盘到本地分支 `release/0.14.0`，HEAD `9159482`（A `a97734c`、C `d4057ad`，基线 `0729ade`）。
> 包含：A 轨——提交时长门禁、位置冻结 120 秒 + 单日上限 12 小时、故障 0 分改待复核、评审历史表、群名单（迁移 0024）+ 提醒关闭（迁移 0025）、video_key 注册表；C 轨——摄像头监测（客户端取像 + 同意 + 标识、服务端接收/存储/留存、教师复核页 + 开关 + 豁免、门禁联动输入，迁移 0026）。
> 不含：**未部署**（生产仍是 0.14.0 部署态，未动生产服务与数据库）；**摄像头开关默认关，未启用**；**贡磊 day01 修复未执行**（只备了 staging 脚本 `fix_gonglei_day01_staging.py`，未跑）；**B 轨日报脚本未装 live**（B 轨另有人做）；0.15.0 未发布、未打包。
> 测试（MING 真机重跑全绿）：Django `tests_prof_batch2` + `tests_watch_camera` 11、接收端 36、前端监测 33 passed + 3 skipped（cv2 缺失按设计跳过）；邻近回归 SC33 Django 17、接收端计时 18、playback_suite 45 全过。修测试只动测试文件：Windows 上 `with sqlite3.connect` 只提交不关闭、连接成环后只靠循环 GC 才释放句柄，测试侧改 `closing()` 显式关闭 + 收尾 `gc.collect()`；另补了 SC33 期望值里的 A 轨新增字段。产品代码未动。

> 2026-11-20 增量状态（后端结构，本条为最新）：
> **`dashboard/views.py` 已不存在**，2656 行 / 84 函数拆成 `dashboard/views/` 包——
> 改页面看 `pages.py`、改 JSON 接口看 `api.py`、改表单跳转看 `actions.py`、导出看 `exports.py`、
> 附件看 `files.py`、健康检查看 `health.py`、协作上传看 `collaboration.py`、跨文件工具看 `common.py`。
> `dashboard/views/__init__.py` 重导出全部旧符号，所以 `views.xxx`、`from dashboard.views import _ensure_assignment_snapshot`
> 这类外部写法**不用改**；新增视图请加到对应子模块，不要往 `__init__.py` 塞实现。
> **教师端统计口径的唯一出口是 `dashboard/selectors.py`**（原来 178 行的 `_teacher_operations_context` 拆成 9 个纯函数）。
> 以后算完成率、日矩阵、排名、范围裁剪，先看这里有没有现成的，不要再在视图里另写一遍。
> 拆分前后做了等价验证：教师首页 HTML、提醒导出 CSV 在新旧实现下逐字相同（仅 CSRF 不同）；后端全量 505 测试通过。
> **本次未部署到生产**：`/srv/studycheck/current` 仍是拆分前的单文件版本，线上行为未变。


> 2026-11-18 增量状态（本条为最新，下面 §1/§2/§3 里写的 0.9.21 是 11-09 的历史基线，已过期）：
> 实测学生端源码版本为 **0.11.4**（`03_前端/storage/_build_version.py` 与 `03_前端/VERSION` 一致），
> 线上更新通道为 **0.11.3**（`updated_at 2026-11-14 22:37`，已于 11-18 拉取线上清单核实）。
> 0.11.4 的版本号变更仍在工作区、**未提交**（Git 里的 `VERSION` 仍是 0.9.21）。
> 播放器 7 项缺陷的修复已按微信交付补丁落到活源 4 个文件（卡顿误报/提示残留/重试泄漏回跳/
> 控件重复布局读写/观看记录接口断连/本地卡住被墙钟补时/会话恢复布尔变字符串），
> 用例验证 9 通过 + JS 21 通过 + 控件 1 通过；**未构建、未发版**，安装包仍是 0.11.3。

> 2026-11-17 增量状态：教师端不再保留“智能分析/基础看板”两套入口，统一进入
> `/teacher/analytics/`。个人逐集作业按学习组汇总目标、观看、作答、提交、剩余和风险，
> 并支持组内个人下钻；旧 `/teacher/advanced-analytics/` 只重定向统一看板。回环分析服务
> 保留为内部计算引擎，不再作为独立产品页面。学生端版本及在线更新通道未变更。

---

## 1. 一句话现状

学生端 v0.9.21，**源码与线上更新通道已核实一致**（2026-11-09 核实）；**基线已锁定 0.9.21**（升版须用户确认）。
**统一开发库已收口**：目录中文化改名已同步进 Git（2265 处重命名），根目录散件已归档，
基线 tag `devlib-20261109` 已打（源码版本仍 0.9.21，未抬版）。
**逐集作业 MD 标准格式已落地**（分集行 + 题面 + `STUDYCHECK_EVAL_V1` + 可选 `STUDYCHECK_MD_SPEC`），
客户端认识规格块并导入期对账，体检工具与规范文档就位。
主要风险从"版本不明"转为"多 AI 并发写入 + 无远端单点 + **多数学生包没有逐集题目**"。

---

## 2. 版本与线上（2026-11-09 核实）

> 🔒 **基线锁定 v0.9.21（2026-11-09 用户指定）**：后续开发、测试、回归一律以 0.9.21 为基准。
> 升版/改版本号须经用户确认后方可执行；任何 AI 接管不得自行抬版。四方已一致（下表）。

| 项 | 值 | 状态 |
|---|---|---|
| 源码真实版本 | **0.9.21**（`storage/_build_version.py`，`build_exe.ps1` 构建时写入） | ✅ 已核实 |
| 源码 `03_前端/VERSION` | 0.9.21（曾漂移在 0.9.18，12:05 已对齐） | ✅ 已修（commit `a73c0f8`） |
| 仓库内 `update_manifest.json` | 0.9.21（曾停在 0.9.15，已同步线上快照） | ✅ 已修（sha256 `52ab113f…`） |
| 线上更新通道 | **0.9.21**，`updated_at 2026-11-05 00:52`，154 786 782 B | ✅ 已核实（拉取线上清单） |
| 后端线上 release | 据 Codex 记录 `sc-20261106-067-homework-batch-count` | ⚠️ 待核实（需 SSH） |
| 更新通道地址 | `https://xn--0trse316ksta.top/updates/update_manifest.json` | — |

**教训（写给下一个 AI）**：真实版本号在 `storage/_build_version.py`，`VERSION` 和仓库内
`update_manifest.json` 是两份没人维护的副本，别被它们误导。改动版本三处对齐：
`storage/_build_version.py` ← `VERSION` ← 线上清单，一次只抬一个，附 sha256。

---

## 3. 源码基线

> 🔒 **开发基线 = v0.9.21**（`storage/_build_version.py` 与 `03_前端/VERSION` 均为 0.9.21，commit `a73c0f8` 对齐）。
> 测试与回归以 0.9.21 行为为准；`pre-restructure-20261109` tag 为整理前安全标记，不是版本基线。

```text
D:\Dev\StudyCheck\   ← 唯一真源（Git 仓库，main 分支）
```

### 3.1 版本控制状态（2026-11-09 22:30 更新）

| 项 | 值 |
|---|---|
| Git 仓库 | `D:\Dev\StudyCheck\.git` |
| 分支 | `main` |
| 提交数 | 20（`a710502` 初始化 → `f2f2c22` 根目录散件归档） |
| 跟踪文件 | 约 2300 个（11-09 改名后重新统计） |
| 提交身份 | 洪铭浩 `minghaohong@users.noreply.github.com` |
| 远端 | **未配置**（用户明确要求只做本地库） |
| 旧 `.git` | 已备份为 `.git-codex-backup`（362MB，Codex 检查点数据，确认无用后可删） |

**基线 tag（回归用）**：

| tag | 指向 | 含义 |
|---|---|---|
| `takeover-20261109` | `a73c0f8`（12:02） | 11:50 接管时的冻结点（版本三方对齐为 0.9.21） |
| `pre-restructure-20261109` | `7936178`（15:01） | 目录整理前的最后一个提交 |
| **`devlib-20261109`** | `f2f2c22`（22:30） | **统一开发库收口基线**（目录改名已同步 Git + 散件归档 + MD 标准格式落地） |

**11-09 22:30 收口做的事**（上一窗口只改了磁盘没同步索引，导致 2305 删除 + 2268 未跟踪）：

- `git add -A` 按内容相似度识别出 **2265 处重命名**（`work/` → `源码工作区/` 等），历史可追溯；
- 根目录 **39 个散件退出跟踪**：项目文档→`文件库/课程资料`、`文件库/交接记录`，
  一次性脚本→`文件库/历史脚本/20261109_根目录散件补回`（从 git 历史恢复，19 个脚本），
  非本项目杂物（微信分析 / PE 装机 / AI 工具备份 / pelican 页面）→ `D:\Dev\个人归档`；
- `.gitignore` 补明文口令排除（`源码工作区/chat-audit-*/create_aiyu_account.py` 写着学生初始密码，
  **该口令已在 11-05 首次提交的 git 历史里，建议给该学生改密码**）。

**接管快照（2026-11-09 11:50，兜底可恢复）**：

| 产物 | 说明 |
|---|---|
| `takeover_snapshot/tracked_changes_20261109_1150.patch` | 当时全量未提交改动（25 KB） |
| `takeover_snapshot/git_status_20261109_1150.txt` | 当时 git status 存档 |
| 影子快照 commit `0712590e61def970f14543545f9ff666a2a090cb` | `git stash create` 产物，恢复：`git checkout <sha> -- .` |
| `takeover_snapshot/untracked_20261109.tgz` | 当时未跟踪文件（39 项，不含 tools/） |

**跟踪范围**：`源码工作区/v0714-independent-20261024/` 主工作区的源码与文档，以及根目录交接文档与工具脚本。

**已排除**（见 `.gitignore`，约 24.6GB）：`release安装包/`（9.3GB）、前端 `user_data` 与 `system`
运行时、测试产物与 SQLite、Node 运行时、静态文件、图片/PDF/Office、6 个历史工作区快照，
以及 `文件库/`（2026-11-09 起，统一开发库汇集区，含学生 PII 与安装包，**禁止入库**）。

### 3.2 遗留问题

**仓库里混入了大量调试脚本和临时文件**：根目录 40 余个散落 `wx_*.py` / `pairs_*.json` /
`diag_*.py` / `*.log`，`04_测试与联调` 下 1023 个文件多为一次性探测脚本；另混有非本项目杂物
（PE 启动盘脚本、微信分析脚本、RouterLab、MasqProbe 等）。不应视为产品代码。
建议后续单独做一轮「源码与杂物分离」（动手前先 `git tag`）。

---

## 4. 版本演进线索（供考古用）

```text
v0.1.x → v0.4.8（10-12 全量交接）
v0.7.4  （10-22 全量交接包）
v0.7.7 ~ v0.7.12（10-22~10-23 连续发版）
v0.7.13/0.7.14（抖音 yt-dlp 兜底引擎，后并入）
v0.8.x  （10-24~）
v0.9.x  （10-25~11-05，现役 0.9.21）
```

每一版的说明文档已汇集到 `文件库\老版本备份\` 与 `文件库\安装包\`
（2026-11-09 起）。统一的版本-文档索引仍是第二待办。

---

## 5. 进行中与未完成（2026-11-09 接管报告 §3 六条线）

| # | 时间 | 内容 | 状态 | 涉及 |
|---|---|---|---|---|
| 1 | 11-06 | 作业进度基线（62 人/目标 6212/基线 2211.35）+ 批量提交按卡累计 | ✅ 已入库并上线 067 | `dashboard/homework_baseline.py` 等 |
| 2 | 11-05~06 | 显式提交材料纳入自查索引 | ✅ 已入库 | `tests/test_v20261105_explicit_submit_material.py` 等 |
| 3 | 11-07 | 旧版客户端 `/api/*` 兼容分流 | 已上线，仅服务器 Caddy 配置 | 仓库只有 `源码工作区/server-connectivity-fix-20261107/` 副本 |
| 4 | 11-07 | 补入艾昱学生账号 | 已上线 | 服务器 `accounts.sqlite3`；仓库有脚本 + 聊天记录（含 PII） |
| 5 | 11-07 | 个人血缘校准（manifest/课程谱系/基线 JSON） | ✅ 已入库 | `06_运维/lineage-calibration-20261107/` |
| 6 | 11-09 上午 | 服务端权威计时：`timer_client.py` + 播放门槛读 MD 时间字段 | **进行中，勿动** | `learning/timer_client.py`、`desktop/playback_controller.py`、`workflows/task_config_generate.py` |

> 第 6 条：10:42–10:56 有并发写入，`estimated_task_minutes`/`task_tier` 仍未参与判断。
> **开工前确认该会话已停**（连续 2 分钟无新 mtime），别踩到别人写到一半的活。

其他待办：

- [x] P0 冻结与归档：分类提交 + 基线 tag（**11-09 22:30 完成**，tag `devlib-20261109`）
- [x] PII 不入库：聊天记录、聊天图片已忽略；明文口令脚本已排除（**注意**：该口令仍留在 git 历史里）
- [ ] **给多数学生补逐集题目**：现役续学包只有 4 名学生（李雅锐 28 / 郑思洁 64 / 林梓佳 69 / 曾镜源 142）
      带题面与判分口径；其余学生的逐集包（黎张浩贤 200 集、叶梓轩 196、黄晓滨 180…）**每集都没有题面和评分块**，
      学生答题窗口是空的、自查无依据。要不要重发，属产品决策，**待用户拍板**。
- [ ] **C++/Qt 124 集课程包出题**：`文件库\课程资料\20261108_仪器上位机C++与Qt_逐集作业.md` 分集行齐全但零题面；
      743 条精校题库不覆盖 BV1ZH4y137ws / BV1N34y1H7x7，需重新命题。
- [ ] 服务器磁盘（10-23 曾 100% 满）重查；SSH `cloud-prod`（100.125.159.7:22）偶发超时，等 1-3 分钟重试
- [ ] 给艾昱账号改初始密码（明文口令在 git 历史里，见 §3.1）

---

## 6. 测试怎么跑（2026-11-09 验证过）

| 检查 | 结果 |
|---|---|
| `python tools/verify/verify_all.py` | **全部通过 65.5 s**（版本一致性 + 后端 check + 后端 3 组 + 前端 3 项回归） |
| 逐集 MD 契约测试 `test_v20261109_md_spec_contract.py` | 7 passed（新增） |
| `test_v20261109_episode_md.py` | 6 passed |
| `python manage.py check` | 0 issues |
| `tests_card_progress` + `tests_groups` + `tests_homework_baseline` | 31 passed，35.7 s |
| 前端课程册导入 `test_v0714_v10_course_book.py` | 6 passed |
| `manage.py test dashboard` 全量 | >300 s 跑不完（疑似联网用例），别用它做回归 |
| `pytest` 快跑 | `pytest dashboard -o python_files="tests_*.py"`（需先 `django.setup()`） |
| `04_测试与联调` md 导入用例（`test_v20261104_real_md_import` / `..._episode_question_scope`） | **fixture 路径已修好**（11-09 统一开发库整理后母本搬了家）：`test_all_four_new_mds_have_clean_structure` 通过；其余走真实导入的用例在本机会卡在 Codex/联网（>12 min 无输出），属环境问题，与代码无关 |

> 注：本机 `py -3.14` 启动器与 Python 3.12/3.14 的 `python.exe` **当前都不可用**（安装目录只剩 `Lib/`），
> 本次用的是 WorkBuddy 自带 Python 3.13（`C:\Users\hong2\.workbuddy\binaries\python\versions\3.13.12`），
> Django 6.1.2 + pytest 9.2.0 齐全，`verify_all.py` 用 `sys.executable` 所以不受影响。

### 6.1 逐集 MD 体检（新增）

```powershell
cd D:\Dev\StudyCheck\源码工作区\v0714-independent-20261024
python tools\verify\check_episode_md.py <md 或目录> [--summary] [--report 报告.md] [--json 报告.json] [--write-spec]
```

规范全文：`源码工作区\v0714-independent-20261024\05_文档\逐集作业MD格式规范_v1_20261109.md`
全库体检结论：`文件库\测试样例\20261109_逐集MD现状结论.md`（288 份 md，0 ERROR）

---

## 7. 副本与存储登记（2026-11-09 更新）

### 7.1 项目副本（详见 `D:\Dev\INDEX.md` 全盘台账）

| 位置 | 内容 | 处理 |
|---|---|---|
| `D:\Dev\StudyCheck\文件库\` | 2026-11-09 全盘汇集：安装包 108 个（14GB）、课程/续学/历史版本/交接文档 | 本库内，gitignore |
| `D:\C盘迁移归档\2026-10-27\` | 10-27 迁移日快照（0.3.x/0.7.x 安装包、Temp-quarantine） | 只读 |
| `E:\UserData\DesktopArchive\` | 桌面归档（v0.7.12 稳定版、v0.9.17、安装包） | 只读冷备 |
| `C:\Users\hong2\Documents\{ChatGPT,Codex,deepseek-harness}\` 与 `E:\UserData\Documents\` 镜像 | 各 AI 工具工作区历史快照 | 只读，见台账 |
| WorkBuddy 会话目录（2026-10-24 / 10-29 / 11-04 / 11-08 等） | 会话残留（实测系统、解包、交付） | 只读，见台账 |

### 7.2 存储结构（当前实测：只有 C/D/E 三盘）

| 盘 | 用途 |
|---|---|
| C (295G) | 系统 + 用户目录（项目文件已清出，勿再放项目文件） |
| D (657G) | **开发主盘**：`D:\Dev` 统一开发项目本地库、`D:\ToolData`、`D:\Archive` |
| E (466G) | 用户数据：`E:\UserData`（Documents/DesktopArchive/ToolData）、游戏 |

**桥接（重要，改代码走 D 盘路径，别从 C 盘 junction 进）：**
- `C:\Users\hong2\Documents\ChatGPT` → junction → `E:\UserData\Documents\ChatGPT`
- `E:\UserData\Documents\ChatGPT\学习实验平台开发` → junction → `D:\Dev\StudyCheck`
- 其余 junction 见 `D:\Archive\STORAGE_MAP.md`；**不要移动或删除任何 junction**

> 注：本文档旧版提到的 F:/G: 冷备盘当前不存在（盘符变动），`F:\ColdArchive` 登记失效。
