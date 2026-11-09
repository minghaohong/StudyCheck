# PROJECT_STATE.md — 当前状态

> **开工必读。** 这里写的是"事实"，不是"计划"。核实不了的一律标 `待核实`。
> 最后更新：2026-11-09 18:30（WorkBuddy 统一开发库整理，吸收当日 11:50 接管报告的核实结果）

---

## 1. 一句话现状

学生端 v0.9.21，**源码与线上更新通道已核实一致**（2026-11-09 核实）；**基线已锁定 0.9.21**（升版须用户确认）。
主要风险从"版本不明"转为"多 AI 并发写入 + 未入库改动 + 无远端单点"。
2026-11-09 上午存在第二会话并发写入（服务端权威计时做到一半），开工前先看 §5 第 6 条。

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

### 3.1 版本控制状态（2026-11-09 更新）

| 项 | 值 |
|---|---|
| Git 仓库 | `D:\Dev\StudyCheck\.git` |
| 分支 | `main` |
| 首次提交 | `a710502` chore: 初始化 StudyCheck 统一开发库 |
| 跟踪文件 | 2258 个 / 约 31.7 MB |
| 提交身份 | 洪铭浩 `minghaohong@users.noreply.github.com` |
| 远端 | **未配置**（用户明确要求只做本地库） |
| 旧 `.git` | 已备份为 `.git-codex-backup`（362MB，Codex 检查点数据，确认无用后可删） |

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

- [ ] P0 冻结与归档：分类提交 + 打 tag `takeover-20261109`（接管报告 §6，需用户点头）
- [ ] PII 不入库：聊天记录、聊天图片、账号脚本已确认要进 `.gitignore`（R3）
- [ ] 服务器磁盘（10-23 曾 100% 满）重查；SSH `cloud-prod`（100.125.159.7:22）偶发超时，等 1-3 分钟重试

---

## 6. 测试怎么跑（2026-11-09 验证过）

| 检查 | 结果 |
|---|---|
| `python manage.py check` | 0 issues |
| `tests_card_progress` + `tests_groups` + `tests_homework_baseline` | 31 passed，35.7 s |
| 前端课程册导入 `test_v0714_v10_course_book.py` | 6 passed |
| `manage.py test dashboard` 全量 | >300 s 跑不完（疑似联网用例），别用它做回归 |
| `pytest` 快跑 | `pytest dashboard -o python_files="tests_*.py"`（需先 `django.setup()`） |
| `04_测试与联调` 3 个 md 导入用例 | 失败原因"未找到 Codex CLI"，环境问题与代码无关 |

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
