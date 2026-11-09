# AGENTS.md — StudyCheck 唯一开发源

> 本文件面向所有参与本项目的 AI 工具（WorkBuddy / Codex / DS Hermes / Claude 等）。
> **开工前必读，收工前必更新 PROJECT_STATE.md 和 CHANGELOG.md。**
>
> 📌 **阅读顺序**：`HANDOVER.md`（我在哪、该干什么）→ 本文件（规则边界）→ `PROJECT_STATE.md`（状态）→ `CHANGELOG.md`（最近改动）
> 只读本文件不看 HANDOVER，你会不知道当前进度和上次任务的遗留坑。

---

## 0. 铁律（违反即为事故）

1. **本目录是唯一真源。** 不要在 `C:\Users\hong2\WorkBuddy\*`、桌面、`D:\C盘迁移归档` 或任何其他路径下另建工程副本。历史副本已冻结为只读归档，见 §5。
2. **动手前先读 `PROJECT_STATE.md`**，确认当前版本、线上 release、未完成项。不要凭记忆或猜测开工。
3. **每次改动结束，必须追加一条 `CHANGELOG.md` 记录**，格式见 §4。没有记录的改动视为没做。
4. **不要提交构建产物**：`dist/`、`build/`、`*.exe`、`*-portable.zip`、`node_modules/`、`.venv/`、`__pycache__/` 已在 `.gitignore` 中排除。
5. **发布相关动作（改 update_manifest、切线上 release、动 GitHub Release）必须单独确认**，不要在批量重构里顺手做掉。

---

## 1. 项目是什么

StudyCheck 是一个学习/作业管理平台，三端组成：

| 端 | 技术 | 位置 |
|---|---|---|
| 学生端（桌面客户端） | Python + WebView UI | `03_前端/` |
| 教师后台 | Django | `02_后端/homework_web/` |
| 学生业务 API | Python HTTP 服务 | `02_后端/receiver/` |
| 安装器 | Inno Setup | `03_前端/installer/StudyCheck.iss` |

- 线上入口：`https://xn--0trse316ksta.top/`
- 教师后台：`https://xn--0trse316ksta.top/teacher/`
- 更新清单：`https://xn--0trse316ksta.top/updates/update_manifest.json`
- GitHub：`https://github.com/minghaohong/StudyCheck`

---

## 2. 目录职责

```text
D:\Dev\StudyCheck\
├─ AGENTS.md              ← 本文件（所有工具的公共约定）
├─ CLAUDE.md              ← Claude/Codex 专用补充
├─ PROJECT_STATE.md       ← 当前状态（版本/线上/未完成项）★开工必读
├─ CHANGELOG.md           ← 改动流水账 ★收工必写
├─ 01_处理过程/            ← 各版本说明、测试报告、根因分析
├─ 02_后端/
│   ├─ homework_web/      ← Django 项目（dashboard/accounts/…）
│   └─ receiver/          ← 学生端业务后端（receiver_server.py / student_flow.py）
├─ 03_前端/
│   ├─ installer/         ← StudyCheck.iss
│   ├─ web_ui_probe/      ← index.html / app.js / styles.css
│   ├─ workflows/ services/ learning/ storage/ update/
│   ├─ build_exe.ps1 build_installer.ps1
│   └─ VERSION update_manifest.json
├─ 04_测试与联调/
├─ 05_产物清单/
├─ 06_运维/               ← 上线与回滚说明
└─ 07_其它/
```

`work/v074-full-audit-20261022` 和 `work/ui-integration-v020-20261008` 是指向
`D:\C盘迁移归档\2026-10-27\学习实验平台开发\work\` 的目录联接（junction），
**只读参考，不要在里面改代码**。

---

## 3. 三个工具的分工约定

为了避免互相覆盖，按下面的边界工作；边界冲突时以 `PROJECT_STATE.md` 里的"当前任务归属"为准。

| 工具 | 适合做的事 |
|---|---|
| WorkBuddy | 跨目录分析、批量重构、文档与交接材料、验收测试编排 |
| Codex | 深度代码修改、多文件联动重构、构建脚本调整 |
| DS Hermes | 单点修复、日志排查、线上运维脚本 |

**接管前自查清单：**
1. `git status` 干净吗？有未提交改动先查明来源。
2. `PROJECT_STATE.md` 里的版本号和你看到的一致吗？
3. 你要改的文件，`CHANGELOG.md` 最近 3 条里有人动过吗？

---

## 4. CHANGELOG 记录格式

每次改动追加一行到 `CHANGELOG.md` 顶部表格：

```markdown
| 2026-11-05 03:40 | WorkBuddy | 迁移脚本 | 修复 video_resolve 回退逻辑 | 03_前端/learning/file_locator.py | 未构建 |
```

字段：时间 / 工具 / 类型（修复·功能·重构·文档·发布） / 摘要 / 涉及文件 / 验证状态。

**验证状态**只能填：`未构建` / `单测通过` / `联调通过` / `已发版`。

---

## 5. 历史副本（冻结只读）

发现新副本时**不要**合并覆盖，先记录到 `PROJECT_STATE.md` 的"副本登记"表。

| 位置 | 说明 |
|---|---|
| `D:\C盘迁移归档\2026-10-27\学习实验平台开发\` | 10-27 从 C 盘迁出的归档，含 v0.7.4 全量交接包 |
| `F:\ColdArchive\03_ToolSessions\WorkBuddy\` | 2026-10-30 前的 WorkBuddy 会话目录（29 个） |
| `D:\StudyCheck_版本汇总_20261105\` | 历次安装包汇总（仅分发包，无源码） |
| `E:\UserData\DesktopArchive\` | 桌面历史交付包 |

---

## 6. 构建与测试

```powershell
# 后端
cd 02_后端\homework_web
python manage.py check

# 前端打包
cd 03_前端
.\build_exe.ps1
.\build_installer.ps1
```

构建产物统一输出到 `05_产物清单/`，不要放桌面或用户目录。

### 提交前必跑（< 2 分钟，2026-11-09 起）

```powershell
cd work\v0714-independent-20261024
py -3.14 tools\verify\verify_all.py
```

四步：版本一致性、`manage.py check`、后端 3 组不联网测试（作业基线/卡片进度/分组）、
前端 3 项回归（课程册导入/显式提交材料/权威计时）。当前实测约 52 s。

**全量 `manage.py test dashboard` 超过 5 分钟且含联网用例，不作为提交门槛**；需要时加 `--full`。

### 提交链路自检（2026-11-09 起）

```text
cd work\v0714-independent-20261024
py -3.14 tools\verify\verify_all.py --with-submit
```

会临时起一个 receiver（独立库、不碰正式数据），跑
导入 → 进度 → 题目绑定 → 识别 → 模拟观看 → 作答 → 跳过自查 → 提交 → 入库 → 云端计数。
Codex 没有额度时，`allow_submit_when_codex_unavailable=True` 才允许「跳过自查直接提交」，
提交状态落到 `needs_manual_review`；没开这个开关会明确提示怎么打开，不会静默失败。

receiver 本地启动需要 `PYTHONPATH=02_后端/homework_web;02_后端/receiver`
（`dashboard` 包与 `student_profile_store` 分别来自这两处）。

### 每次提交都必须带进度（2026-11-09 起）

无论网页端还是桌面端、有无 Codex，提交载荷都必须带两样东西：

- `progress_marker`：这次交到第几集 / 一共多少集（教师端综合进度以它为准）；
- `answers`：`{video_id: {answers, attachments}}`，逐卡答案正文。

后端口径（`dashboard/homework_baseline._is_personal_homework`）认三种信号之一：
作业名含「逐集」/「逐视频」、带 `progress_marker`、带 `answers`。
新增课程/新包时不要让作业名落到规则之外，否则会出现「交成功了但进度不走」。

### 课程 MD 的三条硬规则（2026-11-09 起）

1. **逐集 MD 必须带规格块**：生成脚本写 `<!--STUDYCHECK_MD_SPEC:...-->`（集数、URL、真实时长、
   题面摘要）。导入前跑
   `py -3.14 tools\verify\verify_md_spec.py <md>`，要求 `ok: true`。
2. **观看门槛 = 该集真实时长**：`video_duration_seconds` / `watch_required_seconds` 由分集行
   `- P048 标题｜00:18:57｜url` 解析写入 task_config 与课程项；不允许再出现全局 1200 秒兜底，
   短片（例如 209 秒）必须按 209 秒判定。
3. **本地解析必须与模型解析逐项一致**：`compare_task_configs` 对任务顺序/URL、每集时长、
   题目绑定做对账；任何一项不一致就退回本地解析并写 `parse_warnings`，禁止把模型结果直接入库。

### 版本号只有一个入口

- 手改 `03_前端/VERSION`（X.Y.Z）。
- `build_exe.ps1` / `build_installer.ps1` 构建时回写 `VERSION` 并同步 `storage/_build_version.py`；
  构建末尾调用 `tools\verify\verify_version.py --installer <包>` 校验 manifest 的 version / sha256 / size。
- **不要**直接改 `storage/_build_version.py`（构建产物）或 `update_manifest.json`（发布产物）；
  仓库里的 manifest 只是线上快照。

---

## 7. 工作纪律

- 改动前 `git pull`（如果有远端），改动后 `git add -p` 逐块确认再提交。
- 提交信息格式：`<类型>: <一句话>`，例如 `fix: 修复下载后视频定位失效`。
- 不认识的目录/文件，先问再动，不要"顺手清理"。
- 磁盘空间见 `PROJECT_STATE.md` §存储，迁移相关改动不要动 junction 结构。
