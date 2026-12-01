# StudyCheck 0.13.0 · AI 全权接管说明书

> **交接时间**：2026-12-01 08:20（GMT+8）
> **交接方**：本会话主控 AI（WorkBuddy）
> **接收方**：接手本对话的下一位 AI
> **仓库**：`D:\Dev\StudyCheck`｜**分支**：`release/0.13.0`｜**交接 HEAD**：见 §3
> **一句话结论**：**NOT READY，绝对不要发版。** 8 条门禁只有 2 条 PASS；本地 CI 还有 1 个真实失败用例；0.13.0 尚未抬版、无候选包、无 remote、无真机冒烟。
> **本文档定位**：这是本轮任务的**唯一接管入口**。`HANDOVER.md`（2026-11-09）与 `PROJECT_STATE.md`（2026-11-20）是更早的历史基线，**不能**用来判断 0.13.0 当前状态。读完本文再读 `docs/release/release-checklist-0.13.0.md` 与 `docs/evidence/verify-count-20261201.json` 即可开工。

---

## 0. 接管第一分钟

1. `cd /d/Dev/StudyCheck && git status --short --branch && git log -5 --oneline` —— 确认 HEAD 与工作树。
2. `py -3.14 scripts/verify_count.py` —— 拿到 24 张 verify 的**权威**状态数（不要信任何汇总 MD 里的手写数字）。
3. 读 `docs/release/release-checklist-0.13.0.md` —— 8 条门禁的权威状态与证据位置。
4. 读本文 §7 —— 当前唯一的技术故障，优先修它。
5. **不要做的三件事**：不要抬版 0.13.0、不要发版、不要把 `docs/handover/*` 提交进 Git（原因见 §14.5）。

---

## 1. 身份、环境与唯一真源

| 项 | 值 |
|---|---|
| 唯一真源 | `D:\Dev\StudyCheck`（**不要**在 `C:\Users\hong2\WorkBuddy\*`、桌面、Downloads 另建工程副本） |
| 项目 | StudyCheck，学习/作业管理平台，学生端桌面客户端 + Django 教师后台 + 学生业务 API |
| 主工作根 | `D:\Dev\StudyCheck\源码工作区\v0714-independent-20261024` |
| Python | `D:\Dev\StudyCheck\.venv-studycheck\Scripts\python.exe`（3.14.10，pytest 9.2.0）；系统 `py -3.14` 亦可用 |
| 系统 Python 启动器 | `py -3.14`（用于根目录脚本 `scripts/*.py`） |
| Django 工程 | `<主工作根>\02_后端\homework_web` |
| receiver（计时/上报） | `<主工作根>\02_后端\receiver` |
| 学生端 | `<主工作根>\03_前端` |
| 联调测试 | `<主工作根>\04_测试与联调\tests` |
| gitleaks | `D:\Dev\StudyCheck\tmp\m1-gitleaks\gitleaks.exe`（8.30.1） |
| Muse 协作目录 | `C:\Users\hong2\workbuddy-muse\inbox\`（派活）/ `outbox\`（收结果） |
| Muse 使用说明 | `C:\Users\hong2\Downloads\workbuddy-muse-guide.md`（原文见 §10.1） |
| 本会话原始转录 | `C:\Users\hong2\.workbuddy\projects\c-Users-hong2-WorkBuddy-2026-11-24-21-24-11\430f53b6-1aa2-4088-bed3-bb78dae4b6a9.jsonl` |
| 本轮任务卡 | `文件库\板块交付\20261130_汇总\R1_任务卡_20261201.md` / `R2_任务卡_20261201.md` / `R3_任务卡_20261201.md` |
| PDF 验收基线 | `文件库\板块交付\20261130_汇总\20261130_按项目任务书_整体完成进度.md` §五（8 条门禁）、§六 |
| 库级协议 | `D:\Dev\AI_HANDOVER_PROTOCOL.md`（若存在） |

**Windows 注意**：大量中文目录名；Bash 下路径加引号；`源码工作区/v074-full-audit-20261022` 与 `v020-20261008` 是**只读 junction**，不要写入；`.gitignore` 已排除 `文件库/`。

---

## 2. 铁律、红线与状态口径

### 2.1 状态只用五档

`PASS` / `FAIL` / `BLOCKED` / `NOT RUN` / `N/A`。**没有「大概通过」「应该可以」「PARTIAL」。**

- **PASS 必须同时具备**：可复现命令 + 原始输出或证据文件路径 + 复核人 + 日期。
- **代码存在 ≠ 验收 PASS**；实现线全绿 ≠ 发版线全绿。
- **本地跑过 ≠ CI 通过**（`git remote -v` 为空、Actions 零运行）。
- **工具自测 ≠ 真机演练**；**test client 200 ≠ 教师浏览器真链路**。
- `BLOCKED` 必须写清外部阻塞条件（无 remote / 无真机 / 无干净机 / 无候选包 / 需他人执行）。
- `N/A` 不计分母，必须有正式决策依据（OVERRIDE 或 11-25 分工）。

### 2.2 红级文件清单（后台 agent / Muse 禁止改，只有主控可落）

```
homework_web/urls.py          homework_web/settings.py
dashboard/urls.py             migrations/**
web_desktop_app.py            desktop_app.py
web_ui_probe/index.html       .gitleaksignore
.git/**
```
需要改红级文件时，agent 写 `plans/REQ-*.md`，由主控裁决后落地。本轮已落地的 REQ：Gate 5 教师只读端点、SC-33 参数端点、SC-34 错误看板端点（均已在 `dashboard/urls.py`）。

### 2.3 版本与发布红线

- **不得自行抬版 0.13.0**：`03_前端/VERSION`、`storage/_build_version.py` 的 `APP_VERSION`、`update_manifest.json`、包内 `system/version.json` 目前**全部是 0.12.1**。抬版、改更新清单、切线上 release、动 GitHub Release 必须单独向洪铭浩确认。
- **不得发版**：见 §4，8 条门禁未闭合。
- **不得提交构建产物**：`dist/`、`build/`、`*.exe`、`*-portable.zip`、`node_modules/`、`.venv/`、`__pycache__/`。
- **不得把验收样例假令牌写进新代码**（`[REDACTED]`、`ZZZZ9999`、`dedup-sc34-neg-*` 等）；历史假值指纹已在 `.gitleaksignore` 224 行基线内。
- **改完必做**：追加 `CHANGELOG.md` 一条 + `git commit`。`AGENTS.md` 铁律：没有 CHANGELOG 记录的改动视为没做。
- **PDF 是唯一验收标准**；MD 个人任务书只用于归属，不改变验收条原文。

### 2.4 用户偏好（本会话反复强调）

- 「**重活交给 Muse**」：大批量、可并行的活通过 `workbuddy-muse/inbox/` 派给 Muse，主控只做红级落盘、冲突复核、最终提交与门禁收口；Muse 占 token 大头。
- 「**如实登记，不编造**」：所有结论必须有原始证据；没有就写 FAIL/BLOCKED/NOT RUN。
- 「**全量全速推进**」：能并行就并行，不要串行等待。
- 沟通用**简体中文**。

---

## 3. 精确状态快照（2026-12-01 08:10 实测）

| 项 | 值 |
|---|---|
| 分支 | `release/0.13.0` |
| HEAD | `4f3417a` `SC34: 基于ClientEvent的错误看板聚合/API/路由`（2026-12-01 05:56:50 +08） |
| 提交总数 | 141 |
| `git remote -v` | **空**（无远端，Actions 零运行） |
| 交接时工作树 | 仅有 1 个未跟踪文件 `docs/evidence/SC-03/local-ci-closeout-20261201.md`（Muse 06:12 产出，本次交接已提交） |
| 当前版本号 | **0.12.1**（不是 0.13.0） |
| 0.13.0 安装包 / 便携包 | **不存在**（`release安装包/` 最新只有 0.12.1） |
| `.gitleaksignore` | 224 行；06:10 全历史 142 commits 扫描 `no leaks found` |
| 机器判矩阵 | `py -3.14 scripts/verify_r1r2.py` → **15/15 PASS**（开发实现线） |
| 最新本地 CI | 后端 556 passed；学生端 355 passed；联调 **1 failed** / 998 passed / 11 skipped；版本一致 0.12.1；MD 正向 0 ERROR / 负向预期报红；gitleaks 0 泄露 |

### 3.1 本轮关键提交（倒序，完整时间线用 `git log --format='%h %cI %s' -60`）

| 哈希 | 时间 | 内容 |
|---|---|---|
| `4f3417a` | 05:56 | SC34：基于 ClientEvent 的错误看板聚合 / API / 路由 |
| `aaa52b2` | 05:47 | 矩阵复跑 R1/R2/R3 15/15 |
| `ecb64ad` | 05:46 | SC33：后台参数配置 + 审计 + 运行时读配置 |
| `5232438` | 05:36 | gitleaks 基线扩至 222 |
| `b7a0f53` | 05:33 | SC11/45：ID 检查与 README UTF-8 复核 |
| `8bf1274` | 05:30 | SC05/41：设备令牌提示 + 统计 + 设计文档 + SC41 证据 |
| `ad15eda` | 05:20 | SC01/03/06/08：备份出索引 + CI 说明 + 压测入库 + 快照接线 |
| `1277d29` | 04:59 | Gate8 汇总数字同步（历史数字，已被本文订正） |
| `03bca9e` | 04:57 | SC-01 备份变体移出仓库索引 |
| `d469aec` / `08d1d19` | 04:44 前后 | Gate 8 结论核定 / SC-21 增强 |
| `5c7864a` | ~01:58 | 本地 CI 首轮复跑基线（5 失败） |
| `008a1b2` | 早前 | SC-42 Skill 与 `--verify-remote` 入源码树 |
| `22a0191` | 早前 | H1 隔离见证（11 步全 BLOCKED） |

---

## 4. 8 条发版门禁（权威状态）

> 全文与证据位置：`docs/release/release-checklist-0.13.0.md`。下表为 08:10 复核版。

| # | 门禁 | 状态 | 关键证据 / 缺口 | 解锁动作 |
|---|---|---|---|---|
| 1 | CI 全绿；两端测试通过数 ≥ 上版 | **本地 1 项 FAIL / remote BLOCKED** | `docs/evidence/SC-03/local-ci-closeout-20261201.md`（06:10）：后端 556、学生端 355 全过，联调 1 failed / 998 passed / 11 skipped；无 remote、Actions 零运行 | ① 修 §7 的计时会话复用缺陷；② 配 remote 推分支跑首轮 Actions |
| 2 | 清单三处版本＋包内标记＋sha256 一致 | **FAIL（0.13.0 口径）** | 0.12.1 口径 PASS（`docs/evidence/SC-02/version-consistency.txt`）；0.13.0 未抬版、无产物无清单 | 抬版 0.13.0 → `make_manifest.py` → 重跑一致性并落证（**需用户确认**） |
| 3 | 冒烟 11 步 M1/M2 通过；矩阵 M3–M6 无 P0 | **FAIL** | `docs/evidence/SC-WITNESS/H1_smoke.md` 11 步全 BLOCKED；`docs/smoke_checklist.md`、`docs/release_gate.md` 已入库；无 GUI 预检 PASS 见 `docs/evidence/SC-21/smoke-precheck-20261201.md`；66 格矩阵全 NOT RUN | 另一名成员按清单独立执行 M1/M2 并签字；候选包出来后跑 M3–M6 |
| 4 | 上两版升级数据完整＋快照＋回滚演练 | **BLOCKED** | `docs/release/rollback-0.13.0.md` 纸面方法；`tools/release/upgrade_rollback_drill.py` 用 0.12.1 完成工具自测 E1–E7 PASS；`docs/evidence/SC-08/upgrade-rollback-drill-20261201.md`；0.13.0 候选包缺失 | 构建候选包 → 干净机跑 0.12.1→0.13.0→回滚并留证 |
| 5 | 故意触发异常，看板 5 分钟内可见 | **本地链路 PASS / GUI BLOCKED** | `docs/evidence/SC-34/dashboard-visibility-20261201.md`：真实 HTTP POST `/api/telemetry/events/` 200，0.470s 内 ClientEvent + H2 聚合可见，教师只读路由 200/JSON；`dashboard/error_dashboard.py` 已落 | 教师浏览器真实登录/渲染链路计时；纳入 SC-22 矩阵 |
| 6 | gitleaks 0 泄露 | **PASS** | `docs/evidence/SC-01/gitleaks-baseline-215-20261201.md`（224 行基线）；06:10 扫 142 commits `EXIT=0 / no leaks found` | 维持。注意 KI-10：9 个历史 zip 里的现行 api_token 不在扫描范围，单列处置 |
| 7 | CHANGELOG／已知问题／回滚方法已写 | **PASS（待第二人复核）** | `CHANGELOG.md`、`docs/release/known-issues-0.13.0.md`、`docs/release/rollback-0.13.0.md` 三件齐 | 第二人复核后修订 |
| 8 | 本版所有卡有 verify.md 且结论通过 | **FAIL** | 24 张已填结论；权威重算 **59 PASS / 15 FAIL / 23 BLOCKED / 0 NOT RUN / 9 N/A**，60.8%（§5） | 按 `PDF_COVERAGE_20261201.md` 表 D 清 FAIL；真机/remote/真人 BLOCKED 需外部解锁 |

**汇总：PASS 2（6、7）／FAIL 3（2、3、8）／BLOCKED 3（1、4、5）／NOT RUN 0 → NOT READY。**

---

## 5. 验收数字：三套口径与「已知不一致」

### 5.1 三套口径（不可互替）

| 口径 | 数值 | 含义 | 来源 |
|---|---|---|---|
| 开发实现线 | 机器判 **15/15 PASS**；保守实现分 61.5/109 = 56.4% | 「功能做没做」 | `docs/evidence/R1_R2_verify_matrix.md`、`PROGRESS_R1_R2_R3_20261201.md` |
| verify 验收线（**权威**） | **59/97 = 60.8%** | 24 张 verify 逐行结论 | `py -3.14 scripts/verify_count.py` → `docs/evidence/verify-count-20261201.json` |
| PDF 全量验收线 | 29 卡 / 128 条，主控修订后约 40/111 = 36.0% | 含本期不做的 5 卡 | `docs/evidence/PDF_COVERAGE_20261201.md`（文首修订说明） |

### 5.2 ⚠ 已知数字不一致（接管者必须知道）

本轮多轮「手工改判 → 手工改汇总数字」留下了互相矛盾的汇总值：

| 文件 | 里面写的数字 | 处置 |
|---|---|---|
| `docs/evidence/SC-08-verify-summary-20261201.md` 表一 | 58 / 16 / 24 / 0 / 9 → 59.2% | 已加文首订正，**不作为权威** |
| 同文件 表二 | 58 / 17 / 22 / 0 / 9 → 59.2% | 与表一自相矛盾 |
| `docs/evidence/SC-08-verify-summary-20261201.json` | 58 / 16 / 24 / 0 / 9 | 已加 `superseded_notice` 字段 |
| `docs/release/release-checklist-0.13.0.md` Gate 8（08:10 前） | 58 / 17 / 23 / 0 | 本次交接已改为权威值 |
| `docs/evidence/PDF_COVERAGE_20261201.md` 表 A 各行 | 04:22 初版快照 | 已加文首订正，表 A 保留作过程留痕 |
| `docs/evidence/PROGRESS_R1_R2_R3_20261201.md` | 02:15 快照（217 行基线、本地全绿） | 已加文首订正 |

**权威规则**：`plans/SC-*-verify.md` 逐行「结论」列是唯一数据源；任何汇总数字一律用 `scripts/verify_count.py` 重算。该脚本按「倒数第 3 列」取状态（证据列常含内嵌 `|`，不能按固定列号 4 取），实测 106 条全部解析、0 漏行。

**权威结果（2026-12-01 08:10，HEAD `4f3417a`）**：

```
cards=24  items=106  scored=97
PASS=59  FAIL=15  BLOCKED=23  NOT_RUN=0  N/A=9
pass_rate=0.6082  (59/97)
卡级：4 PASS / 9 FAIL / 10 BLOCKED / 1 N/A
```

---

## 6. 24 张 verify 逐卡状态（权威）

| 卡 | 条 | P | F | B | NR | NA | 卡状态 | 最大 blocker |
|---|---:|---:|---:|---:|---:|---:|---|---|
| SC-01 | 5 | 3 | 1 | 0 | 0 | 1 | FAIL | 新令牌未生成；9 个历史 zip 未处置（KI-10） |
| SC-02 | 4 | 3 | 0 | 0 | 0 | 1 | PASS | 干净机 0.12.0 环境与 0.13.0 候选包缺失 |
| SC-03 | 4 | 1 | 0 | 3 | 0 | 0 | BLOCKED | remote Actions 未跑 |
| SC-04 | 5 | 3 | 1 | 0 | 0 | 1 | FAIL | 401 负例属 L3 接口边界未取得验收证据 |
| SC-05 | 4 | 3 | 1 | 0 | 0 | 0 | FAIL | 设计评审未签字；红级 UI 激活入口 REQ |
| SC-06 | 3 | 3 | 0 | 0 | 0 | 0 | PASS | 压测脚本已入库（`tools/stress/backend_wal_stress.py`） |
| SC-07 | 3 | 3 | 0 | 0 | 0 | 0 | PASS | 交付说明与复现命令已入库 |
| SC-08 | 4 | 2 | 0 | 2 | 0 | 0 | BLOCKED | 实机崩溃回退 R3 / 真机恢复 R4 未演练；快照代码层已完成并接线 |
| SC-09 | 5 | 0 | 4 | 0 | 0 | 1 | FAIL | 测试服未安装、deploy.sh 无回滚、企微 webhook 为空 |
| SC-11 | 5 | 1 | 4 | 0 | 0 | 0 | FAIL | 无 PR/前后输出/截图；ID 严格模式因 93 个预期新增 FAIL |
| SC-12 | 5 | 4 | 1 | 0 | 0 | 0 | FAIL | 启动耗时未接入启动序列、无前后对比 |
| SC-13 | 4 | 3 | 0 | 1 | 0 | 0 | BLOCKED | 真实服务端补报计时 / 反馈包解压 / 禁用态计数未做 |
| SC-15 | 4 | 0 | 0 | 0 | 0 | 4 | N/A | 整卡 N/A（11-25 分工本期不做） |
| SC-21 | 3 | 0 | 0 | 3 | 0 | 0 | BLOCKED | 独立成员真机执行未发生 |
| SC-22 | 4 | 1 | 0 | 3 | 0 | 0 | BLOCKED | 0.13.0 候选包不存在、六快照未就绪、66 格 NOT RUN |
| SC-23 | 4 | 3 | 0 | 1 | 0 | 0 | BLOCKED | remote Actions 未跑；金标准复核待第二人 |
| SC-24 | 4 | 1 | 1 | 2 | 0 | 0 | FAIL | 难度档位三宽截图缺失；2 名学生试用未发生 |
| SC-25 | 4 | 0 | 0 | 4 | 0 | 0 | BLOCKED | 需连续两周运行与周报（首期 2026-12-04） |
| SC-31 | 7 | 6 | 0 | 0 | 0 | 1 | PASS | 金标准复算待第二人（#7 N/A） |
| SC-33 | 3 | 2 | 0 | 1 | 0 | 0 | BLOCKED | 学生端/真机一致性需 Gate3/Gate5 链路复核 |
| SC-34 | 5 | 4 | 1 | 0 | 0 | 0 | FAIL | 灰度真实数据缺、默认版本配对未做、五分钟真链路未发生 |
| SC-41 | 7 | 6 | 1 | 0 | 0 | 0 | FAIL | 附录 A.5 原件未入库；remote Actions 未跑 |
| SC-42 | 4 | 3 | 0 | 1 | 0 | 0 | BLOCKED | 真实 B 站远端核对未跑（仅本地 fixture 通过） |
| SC-45 | 6 | 4 | 0 | 2 | 0 | 0 | BLOCKED | 干净机 30 分钟与 remote CI 基准缺失 |

本期不做、无 verify 骨架的 5 卡：SC-14 / SC-32 / SC-35 / SC-43 / SC-44（PDF 全量审计中 21 条全部 NOT RUN）。

---

## 7. ⚠ 当前唯一技术故障：`test_timer_session_reuse_keeps_effective_seconds`

**这是接管后第一件该修的事**，它使 Gate 1 的「本地全绿」不成立。

### 7.1 精确复现（08:10 在 `4f3417a` 上实测）

```bash
cd /d/Dev/StudyCheck/源码工作区/v0714-independent-20261024/04_测试与联调
/d/Dev/StudyCheck/.venv-studycheck/Scripts/python.exe -m pytest \
  tests/test_v060_student_flow.py::test_timer_session_reuse_keeps_effective_seconds -q
```

```
FAILED tests/test_v060_student_flow.py::test_timer_session_reuse_keeps_effective_seconds
>  assert after["effective_seconds"] == pytest.approx(5, abs=0.01)
E  assert 0.0 == 5 ± 0.01
1 failed in 0.55s   EXIT=1
```

用例逻辑：`get_or_create_session` 建会话 → 连续两次 `apply_heartbeat`（`client_timestamp=1000.0/1005.0`，`heartbeat_seq=1/2`，`foreground=True`，`playing=True`）→ 期望累计 5 秒有效时长，实际 0.0。

### 7.2 已确认的事实

- 独立最小复现同样得到 0.0；`learning_sessions` 行里 `last_server_epoch=1005.0`、`last_foreground=1`、`last_playing=1`、`effective_seconds=0.0`，说明两次心跳**已落库**。
- 该失败在 06:10 全量联调（HEAD `4f3417a`）与 08:10 单用例复跑表现完全一致；Muse 判定为**既有问题、非本轮收口改动引入**（`5c7864a` 时同样失败）。
- `docs/release/known-issues-0.13.0.md` KI-08 曾写「精确复跑与全量联调中均通过」，**该表述已作废**，本次交接已订正。
- R2-B3 机器判矩阵仍显示 SC-33 接线 PASS，但那是静态/单测口径，**不能覆盖这个失败**。

### 7.3 根因线索（未最终定位，交给接管者）

按以下顺序排查 `源码工作区/v0714-independent-20261024/02_后端/receiver/timer_store.py`：

1. `apply_heartbeat`（约 377 行起）：区间 `delta` 的计算分支——`prev_epoch is None` 时 `reason="session_start"` 且 `delta=0`；第二个心跳才应产生 `delta=5`。检查 `gap > params.gap_seconds` 判定、`prev_active/cur_active` 判定是否被 `interaction_ok` 缺字段影响。
2. `_normalize_hb`（约 759 行）与 `_instant_ok`（约 852 行）：`interaction_ok=None` 的历史缺陷曾修过一次；`apply_heartbeat` 调用未传 `interaction_ok`，DB 里 `sc33_interaction_ok` 为 NULL，需确认 lenient 策略下是否被当作「无交互 → 不计时长」。
3. `load_decision_params` / 运行时配置接线（约 1061 行起，05:46 `ecb64ad` 新增）：`apply_heartbeat` 现在从配置文件读 `DecisionParams`，检查默认 `gap_seconds` 与 `missing_field_policy` 是否与 `evaluate_effective_seconds` 的预期一致。
4. `evaluate_effective_seconds` 里 facts 的组装（约 546–570 行）：`SELECT` 是否取全 `sc33_*` 字段、两行心跳是否足以构成一个有效区间。

### 7.4 修复与验证要求

- 只改 `receiver/timer_store.py` 或对应测试，不动红级文件。
- 修完跑：`py -3.14 -m unittest receiver.test_timer_decision_sc33 -v`（18 例）、单用例、以及**全量联调** `python -m pytest 04_测试与联调\tests -q`（约 278 秒）确认 0 失败。
- 留原始输出证据到 `docs/evidence/SC-03/`，更新 `known-issues` KI-01/KI-08 与 `release-checklist` Gate 1。
- **不要**为了变绿而改断言或跳过用例。

---

## 8. 本期已完成工作全清单

### 8.1 R1（契约与骨架）
- 三份接口契约：`docs/contracts/client_event.md` / `repair_queue.md` / `assignment_version.md`；裁决记在 `OPEN-ISSUES.md`（OI-01 `old_url`、OI-02 `status`、OI-03 H2 fixture）。
- 24 张 `plans/SC-*-verify.md` 骨架 → 已全部填结论。
- H2 待修复清单导出（15 字段）；依赖锁定 `requirements-lock.txt`、bootstrap、README 收口。
- H2 fixture 契约化修正：修正前 27 组 / 7 个整组消失 → 修正后 **34 组 / 0 个整组消失**，`dashboard/tests_repair_queue.py` 26 passed。

### 8.2 R2（后端与工具）
- SC-23 学生分母统一、完成率单一实现 + 金标准测试；SC-31 六指标定稿（`02_后端/docs/metrics.md` §4，正确率按题计数）；SC-33 有效时长接线（D1–D5，18 例）。
- telemetry 合一（`correlation_id` + Feedback 工单 + 迁移 `0002_telemetry_merge.py`，29 例）。
- SC-41 / SC-42：远端 MD 体检 `--verify-remote`、±2s 容差、24h 缓存、100 分制 Skill、10 集样例 0 ERROR；CI md-check 真门禁；6 类反例测试。
- 本地 CI 六类作业复跑证据链（首轮 5 失败 → 收口 1 失败）。

### 8.3 R3（客户端与 UI）
- `services/telemetry_sink.py`（9 例）、`app_logging.py` 双入口钩子（12 例）、全局错误转发。
- 反馈弹窗（8 类）+ 难度徽标 + 底部取消绑定 + 样式补口；本地桥接端点 `/api/telemetry/report`、`/api/feedback/submit`（**入队即成功，未外网真发**）。
- H1/H2 隔离见证：`docs/evidence/SC-WITNESS/H1_smoke.md`（11 步全 BLOCKED）、`H2_recompute.md`。

### 8.4 门禁证据与收口（本轮后半程）
- 发布三件套：`docs/release/known-issues-0.13.0.md`（KI-01～KI-10）、`rollback-0.13.0.md`、`release-checklist-0.13.0.md`。
- PDF 全量覆盖审计：`docs/evidence/PDF_COVERAGE_20261201.md` + `.json`（29 卡 / 128 条 / 表 A–D）。
- Gate 4：`tools/release/upgrade_rollback_drill.py`（dry-run / --execute / --selftest），0.12.1 工具自测 E1–E7 PASS；0.13.0 候选包缺失 → BLOCKED。
- Gate 5：`tools/verify/dashboard_visibility.py`，真实 HTTP 投递 0.470s 可见；新增 `dashboard/telemetry_visibility.py` 教师只读路由。
- Gate 8：24 张 verify 全部填结论 + 汇总（数字已订正，见 §5）。
- SC-21：`docs/smoke_checklist.md`（11 步）、`docs/release_gate.md`（P0 门禁）、`tools/verify/smoke_precheck.py` 无 GUI 预检。
- SC-22：`tools/verify/clean_machine_matrix.py` + 66 格 NOT RUN 状态矩阵 + 执行计划。
- SC-08：`services/user_data_snapshot.py`（13 测试）+ `update/version_manager.py` 回退上报 + `web_desktop/actions.py` 热更新前快照接线；341 前端全量回归通过。
- SC-33：`dashboard/sc33_config.py` + 11 测试 + `receiver/timer_store.py` 运行时读配置。
- SC-34：`dashboard/error_analytics.py` + `error_dashboard.py` + 18 测试（基于 ClientEvent，无 fixture）。
- SC-05/SC-06/SC-07/SC-11/SC-41/SC-45 证据补口：设备令牌统计、设计文档、WAL 压测、交付说明、ID 检查、README UTF-8、MD 反例。
- gitleaks 基线 58 → 224 行，全历史 0 泄露。

---

## 9. 待办清单（按优先级，带验收条件）

### P0 — 挡发版，必须先做
1. **修 §7 计时会话复用缺陷** → 单用例 + 18 例专项 + 全量联调 0 失败，证据落盘。
2. **配 remote + 跑首轮 GitHub Actions** → Actions 运行记录全绿；`README.md` 里 `{{CI_BADGE_ORG}}/{{CI_BADGE_REPO}}` 占位符替换。解锁 SC-03×3、SC-23-2、SC-41、SC-45-6 等 6+ 条 BLOCKED。
3. **抬版 0.13.0 + 构建安装包/便携包 + 更新清单**（**需洪铭浩确认**）→ `make_manifest.py --check-only` 通过、三处版本 + 包内标记 + sha256 一致；解锁 Gate 2、Gate 4、SC-22。
4. **独立成员真机执行冒烟 11 步 M1/M2** → 每步截图/日志/回执/JSON + 签字；候选包出来后跑 M3–M6 66 格矩阵。
5. **干净机升级/回滚真演练**（0.12.1 → 0.13.0 → 回滚）→ 用 `upgrade_rollback_drill.py --execute` 在 workdir 演练 + 真机 R1–R5 清单。

### P1 — 清 FAIL（按 PDF_COVERAGE 表 D）
6. SC-09 测试服：`docs/cloud.md` 实操、`deploy.sh` 加备份回滚、企微 webhook 配置、2 分钟告警实测。
7. SC-11 证据链：补 PR / 前后输出 / 截图；`ui_id_check.py` 严格模式需处理 93 个预期新增 ID。
8. SC-12 启动耗时接入启动序列 + 前后各 5 次中位数对比。
9. SC-24 难度档位三宽截图 + 2 名学生试用；主控裁定 PDF 口径 vs MD 缩范围口径。
10. SC-34 灰度真实数据 + 默认版本配对 + 五分钟端到端真触发计时。
11. SC-41 归档附录 A.5 原件（实测仅 2 张错配 P008/P035，验收目标「11 张」需更正裁定）。
12. SC-42 真实 B 站远端核对全绿并留证。
13. SC-05 设计评审真人签字；红级 UI 激活入口 REQ。
14. SC-01 新令牌生成 + 9 个历史 zip 处置意见（KI-10，**旧令牌不轮换、不停用**的 OVERRIDE 仍在）。
15. 教师浏览器真链路（Gate 5 GUI 部分）计时证据。

### P2 — 收尾与一致性
16. 用 `scripts/verify_count.py` 重算后，**统一** `SC-08-verify-summary-20261201.*` 与 `PDF_COVERAGE_20261201.*` 的表内数字（本次交接只加了文首订正，未逐行改表）。
17. 第二人复核 `known-issues` / `rollback` / `CHANGELOG` 三份文档（Gate 7 的 PASS 只是「已写」）。
18. SC-45 干净机 30 分钟实录 + remote CI 基准比对。
19. `window.__studycheckTelemetry` 注入桥（KI-09，当前走 fallback 本地端点）。
20. 遥测外网真发实测（配后端 URL/令牌后）。

---

## 10. 协作体系

### 10.1 Muse（夏望）文件协作协议

原文：`C:\Users\hong2\Downloads\workbuddy-muse-guide.md`。要点：

- **派活**：在 `C:\Users\hong2\workbuddy-muse\inbox\` 新建 `.md`，文件名英文 + 时间，如 `20261201-0545-local-ci-closeout.md`；内容写清「任务 / 相关文件（绝对路径）/ 背景 / 完成标准」；**一个任务一个文件**；不要放密码/token/密钥；UTF-8。
- **收结果**：Muse 每 1 分钟查一次 inbox，做完在 `outbox\` 写同名 + `.result.md`。主控定期检查 outbox。
- **反馈**：写 `FEEDBACK-` 开头的文件放 inbox，Muse 会读并用到下次任务。
- **边界**：Muse 走 SSH 操作文件、不碰 GUI；删数据/改生产/动钱等高危操作会先问洪铭浩，不要直接派。
- **本会话已派 14 项**（0148/0150–0158/0455–0460/0545），**全部已有 `.result.md`**，最后一项 `20261201-0545-local-ci-closeout.result.md`（06:12）。另有若干 `MESSAGE-skip-*` / `MESSAGE-continue-*` 用于跳过或催队列。
- **用户明确偏好**：重活交给 Muse，主控只做红级落盘、冲突复核、最终提交与门禁收口。

### 10.2 后台 agents（本会话派过并全部完成）

| 名称 | 任务 | 关键产出 |
|---|---|---|
| `pdf-coverage` | PDF 29 卡 128 条全量覆盖审计 | `docs/evidence/PDF_COVERAGE_20261201.md/.json` |
| `gate4-upgrade` | 升级/回滚演练工具 + 证据 | `tools/release/upgrade_rollback_drill.py`、`docs/evidence/SC-08/upgrade-rollback-drill-20261201.*` |
| `gate5-visibility` | 看板 5 分钟可见性 E2E | `tools/verify/dashboard_visibility.py`、`docs/evidence/SC-34/dashboard-visibility-20261201.*` |
| `verify-conclusions` | 24 张 verify 填结论 | `plans/SC-*-verify.md`、`docs/evidence/SC-08-verify-summary-20261201.*` |
| `sc08-snapshot` | 用户数据快照/回退 | `services/user_data_snapshot.py`、`tests/test_user_data_snapshot.py`、`docs/evidence/SC-08/*` |
| `sc33-config` | 后台参数配置端点 | `dashboard/sc33_config.py`、`tests_sc33_config.py`、`plans/REQ-GATE33-*` |
| `sc34-dashboard` | 错误看板聚合/API | `dashboard/error_analytics.py`、`error_dashboard.py`、`tests_error_dashboard.py` |

**给 agent 的通用约束模板**（继续派活时复用）：禁止 git 写操作、禁止改红级文件、需要路由时只写 REQ、状态只用五档、没有原始证据不许 PASS、不声称真机/GUI/remote 已通过、产出写证据 MD + JSON、不输出完整密钥。

### 10.3 未落地的 REQ 清单

| REQ | 内容 | 状态 |
|---|---|---|
| REQ-GATE5-1 | 教师只读 telemetry 端点 | **已落地**（`dashboard/urls.py:40`） |
| REQ-GATE33 | `teacher/api/sc33-params` 路由 | **已落地**（`dashboard/urls.py:45`） |
| REQ-SC34-ROUTE | `teacher/api/error-dashboard` 路由 | **已落地**（`dashboard/urls.py:49`） |
| REQ-1（Muse 06:12 提） | 修计时会话复用累计逻辑 | **未做**，见 §7 |
| Gate 4 | 构建 0.13.0 候选包 + M6 真机排期 | **未做** |
| SC-08 | 设置页「从快照恢复」UI 入口、`web_desktop_app.py` 启动入口接线 | **未做**（红级需 REQ） |
| SC-05 | 红级 UI 激活入口 | **未做** |

---

## 11. 命令速查（全部可复现）

```bash
# ---- 仓库状态 ----
cd /d/Dev/StudyCheck
git status --short --branch && git log -10 --oneline && git remote -v

# ---- 权威验收数字（每次改 plans 后必跑）----
py -3.14 scripts/verify_count.py
py -3.14 scripts/verify_count.py --out docs/evidence/verify-count-YYYYMMDD.json

# ---- 开发实现线机器判矩阵 ----
py -3.14 scripts/verify_r1r2.py          # 15/15 PASS

# ---- gitleaks（改动后必跑）----
tmp/m1-gitleaks/gitleaks.exe detect --source . --log-opts=--all \
  --report-format json -r tmp/verify_all_gitleaks.json --redact
# 新增假值命中时：把 Fingerprint 追加到 .gitleaksignore 再重扫；更新基线证据文档

# ---- 后端测试（Django）----
cd 源码工作区/v0714-independent-20261024/02_后端/homework_web
export DJANGO_SECRET_KEY="ci-test-only-dummy-secret-key-not-for-production-0123456789abcdef0123456789"
export DJANGO_DEBUG="false"
export DJANGO_DATABASE_PATH="/d/Dev/StudyCheck/tmp/xxx.sqlite3"
export REVIEW_DATABASE_PATH="/d/Dev/StudyCheck/tmp/xxx-review.sqlite3"
/d/Dev/StudyCheck/.venv-studycheck/Scripts/python.exe manage.py test dashboard telemetry -v 1
# 定向示例：
#   manage.py test dashboard.tests_error_dashboard dashboard.tests_sc33_config -v 1

# ---- 学生端 / 联调 ----
cd 源码工作区/v0714-independent-20261024
/d/Dev/StudyCheck/.venv-studycheck/Scripts/python.exe -m pytest 03_前端\tests -q
/d/Dev/StudyCheck/.venv-studycheck/Scripts/python.exe -m pytest 04_测试与联调\tests -q
# 注意：从 03_前端 目录单独点名测试文件时 cwd 必须是 03_前端，否则 services 导入失败（不是测试失败）

# ---- receiver 专项 ----
cd 源码工作区/v0714-independent-20261024/02_后端
py -3.14 -m unittest receiver.test_timer_decision_sc33 -v

# ---- 版本一致性 / MD 体检 ----
cd 源码工作区/v0714-independent-20261024
py -3.14 tools/release/make_manifest.py --check-only
py -3.14 tools/verify/check_episode_md.py docs/evidence/SC-42/generated_10ep --strict
py -3.14 tools/verify/check_episode_md.py <MD> --verify-remote \
  --remote-fixture docs/evidence/SC-41/remote-fixture.json --strict
# 负向样例退出码 1 = 预期报红 = 通过

# ---- 发版门禁工具 ----
py -3.14 tools/verify/clean_machine_matrix.py --precheck --version 0.13.0
py -3.14 tools/verify/clean_machine_matrix.py --help
py -3.14 tools/verify/smoke_precheck.py --version 0.13.0 --out docs/evidence/SC-21
py -3.14 tools/verify/dashboard_visibility.py --help
py -3.14 tools/release/upgrade_rollback_drill.py --help   # 默认 dry-run

# ---- 对话长文本重建 ----
py -3.14 scripts/export_conversation.py
```

**Django 测试环境变量**：`DJANGO_SECRET_KEY` 用上面的测试专用假密钥；`DJANGO_DEBUG=false`（部分 agent 用 `true`，两者都能跑）；两个库路径指向 `tmp/` 或系统临时目录，**不要指向仓库真实库**。

---

## 12. 文件地图

| 类别 | 路径 |
|---|---|
| 接管入口 | `AI_TAKEOVER_HANDOVER.md`（本文）、`docs/handover/AI_TAKEOVER_HANDOVER_FULL.md`（自包含超长版） |
| 历史交接 | `HANDOVER.md`（11-09）、`PROJECT_STATE.md`（11-20）、`AGENTS.md`（铁律）、`CLAUDE.md` |
| 门禁 | `docs/release/release-checklist-0.13.0.md`、`known-issues-0.13.0.md`、`rollback-0.13.0.md` |
| 冒烟/P0 | `docs/smoke_checklist.md`、`docs/release_gate.md` |
| 验收审计 | `docs/evidence/PDF_COVERAGE_20261201.md/.json`、`SC-08-verify-summary-20261201.md/.json`、**`verify-count-20261201.json`（权威）** |
| 机器矩阵 | `docs/evidence/R1_R2_verify_matrix.md`、`PROGRESS_R1_R2_R3_20261201.md` |
| 契约 | `docs/contracts/OPEN-ISSUES.md`、`client_event.md`、`repair_queue.md`、`assignment_version.md`、`docs/h2_repair_queue_contract.md` |
| 核查表 | `plans/SC-*-verify.md`（24 张）、`plans/REQ-GATE33-sc33-config-routes.md` |
| 本地 CI | `docs/evidence/SC-03/local-ci-rerun-20261201.md`、`local-ci-closeout-20261201.md`（最新）、`tmp/local-ci-closeout-20261201/`（原始日志 + summary.json） |
| 隔离见证 | `docs/evidence/SC-WITNESS/H1_smoke.md`、`H2_recompute.md` |
| 各卡证据 | `docs/evidence/SC-01`～`SC-45`（按编号分目录） |
| 工具 | `scripts/verify_r1r2.py`、`scripts/verify_count.py`、`scripts/export_conversation.py`；`<主工作根>/tools/verify/*`、`tools/release/*`、`tools/stress/*` |
| CI 配置 | `.github/workflows/ci.yml` |
| 任务卡 | `文件库/板块交付/20261130_汇总/R{1,2,3}_任务卡_20261201.md`、`20261130_按项目任务书_整体完成进度.md` |
| 会话长文本 | `docs/handover/20261201-conversation-*.md/.jsonl`（见 §14） |

---

## 13. 风险与陷阱清单

1. **数字不一致**：见 §5.2。任何汇总 MD 的手写数字都别信，用 `scripts/verify_count.py`。
2. **`docs/handover/*` 不能进 Git**：会话全文含验收样例假令牌与内部推理文本，入库会触发 gitleaks 并污染历史（Gate 6 会从 PASS 掉下来）。已在 `.gitignore` 排除。
3. **KI-10 历史 zip**：9 个 zip 里有现行 api_token，不在 gitleaks 扫描范围；OVERRIDE 规定旧令牌不轮换、不停用，但要单列处置意见，且不要再分发这些 zip。
4. **本地 ≠ remote**：`git remote -v` 为空，`ci.yml` 里的 `{{CI_BADGE_ORG}}/{{CI_BADGE_REPO}}` 是占位符；没跑过 Actions。
5. **0.12.1 不是 0.13.0**：所有「版本一致性 PASS」证据都是上版口径，别误当本版。
6. **工具自测 ≠ 真演练**：Gate 4 的 E1–E7 是 0.12.1 同版本在 workdir 的合成数据自测。
7. **test client ≠ 浏览器**：Gate 5 教师路由用 `force_login` 验证，不是真实浏览器渲染。
8. **入队即成功**：本地桥接端点不真发外网（KI-09）。
9. **junction 只读**：`源码工作区/v074-full-audit-20261022`、`v020-20261008`。
10. **`文件库/` 被 .gitignore 排除**：SC-01 的 8 个备份变体已 `git rm --cached` 并留在 `文件库/归档备份/20261201_SC01_bak_variants/`，磁盘上还在，索引里已无。
11. **中文路径 + Windows 编码**：PowerShell 处理非 ASCII 路径易乱码，优先用 Bash + 引号路径。
12. **不要改断言让测试变绿**：本会话多次因「收窄检查口径」被独立复核打回（SC-01 #3 就是典型）。

---

## 14. 本对话全套长文本

用户要求接管材料里包含**本会话从 2026-11-24 21:24 到 2026-12-01 08:26 的完整对话长文本**（长文本于 08:26 冻结导出；此后本会话新增的仅是本次交接提交动作，其内容即本文档本身）。以下文件与本文档同属一个接管材料包；所有内容由 `py -3.14 scripts/export_conversation.py` 从原始会话转录机械导出，可随时重建。

### 14.1 长文本交付清单

| 文件 | 规模 | 内容 |
|---|---:|---|
| `docs/handover/AI_TAKEOVER_HANDOVER_FULL.md` | ~8.4 MB | **单文件自包含版**：本文全文 + 附录 Z「全量逐条转录」。真正「一个 MD 内含全套对话长文本」 |
| `docs/handover/20261201-conversation-full.md` | 8,273,195 B | 机械全量逐条转录：547 条 message、1108 条 reasoning、1544 次工具调用、1540 条工具结果，共 4773 个编号条目，带时间戳；元数据类（session-meta / file-history-snapshot / credit-usage 等）只计数量不展开 |
| `docs/handover/20261201-conversation-dialogue.md` | 1,731,646 B | 对话主干：仅 user / assistant 文本消息原文（脱敏），含系统注入块 |
| `docs/handover/20261201-conversation-dialogue-clean.md` | 1,652,311 B | 剥离 `system-reminder` / `compact-summary` 注入后的干净主干，168 个 USER 块、382 个 ASSISTANT 块 |
| `docs/handover/20261201-conversation-index.md` | 42,535 B | 按小时分段的时间索引 + 全部用户指令清单 |
| `docs/handover/20261201-conversation-raw.jsonl` | 22,256,602 B | 原始会话 JSONL 本地副本（6840 条记录，22 MB），防止原路径失效 |
| 原始转录（外部） | 21,980,938 B | `C:\Users\hong2\.workbuddy\projects\c-Users-hong2-WorkBuddy-2026-11-24-21-24-11\430f53b6-1aa2-4088-bed3-bb78dae4b6a9.jsonl` |

### 14.2 重建命令

```bash
cd /d/Dev/StudyCheck
py -3.14 scripts/export_conversation.py
# 可选：指定其它会话
py -3.14 scripts/export_conversation.py --jsonl <绝对路径> --out-dir docs/handover
```

### 14.3 时间索引（按小时，来自 `-index.md`）

| 时段 | 条目数 | 用户指令 | 工具调用 |
|---|---:|---:|---:|
| 2026-11-24 21:00 | 239 | 8 | 135 |
| 2026-11-24 22:00 | 108 | 3 | 61 |
| 2026-11-25 16:00 | 136 | 9 | 65 |
| 2026-11-25 17:00 | 40 | 3 | 27 |
| 2026-11-25 22:00 | 49 | 2 | 36 |
| 2026-11-26 13:00 | 63 | 2 | 34 |
| 2026-11-30 21:00 | 152 | 17 | 89 |
| 2026-11-30 22:00 | 217 | 42 | 136 |
| 2026-11-30 23:00 | 16 | 2 | 13 |
| 2026-12-01 00:00 | 218 | 34 | 155 |
| 2026-12-01 01:00 | 256 | 27 | 224 |
| 2026-12-01 02:00 | 157 | 1 | 156 |
| 2026-12-01 03:00 | 83 | 0 | 83 |
| 2026-12-01 04:00 | 163 | 6 | 157 |
| 2026-12-01 05:00 | 161 | 6 | 155 |
| 2026-12-01 06:00 | 3 | 0 | 2 |
| 2026-12-01 08:00 | 45 | 6 | 28 |

### 14.4 全部用户指令原文（脱敏）

见下方 §14.4 正文，由导出脚本从 `-dialogue-clean.md` 逐条提取；超长条目（如 08:05 的上下文压缩摘要）截断并指向全量文件。

共 **168 条** USER 记录（含系统转发的 teammate 消息与上下文压缩摘要）。以下为脱敏原文；单条超过 6000 字符的压缩摘要仅保留开头并指向全量文件。

<details><summary>[0001] 2026-11-24 21:24:20 · USER</summary>

```text
读取电脑上的个人ai知识库
```

</details>

<details><summary>[0037] 2026-11-24 21:25:42 · USER</summary>

```text
@image#1:Clipboard_Screenshot.png
<image_local_path>C:\Users\hong2\.workbuddy\clipboard-images\clipboard-2026-11-24T13-25-42-960Z-72631574.png</image_local_path>
```

</details>

<details><summary>[0063] 2026-11-24 21:28:37 · USER</summary>

```text
现在ssh连接我服务器
```

</details>

<details><summary>[0096] 2026-11-24 21:30:28 · USER</summary>

```text
studycheck的用户前端连不上后端了，所有人都连不上
```

</details>

<details><summary>[0185] 2026-11-24 21:37:46 · USER</summary>

```text
@image#1:40f1c3822f42cea8522503719d8b1f72.jpg @image#2:d1b44d090241270fe83cf1047513f503.png @image#3:c04f2df825c80dabb02f63e9d1e2d684.png v0.12.0
<image_local_path>D:\微信\xwechat_files\wxid_goxd63pe66mv32_3c00\temp\RWTemp\2026-11\d8571d9a73d74cad01b77d96bca82822\40f1c3822f42cea8522503719d8b1f72.jpg</image_local_path>
<image_local_path>D:\微信\xwechat_files\wxid_goxd63pe66mv32_3c00\temp\RWTemp\2026-11\d8571d9a73d74cad01b77d96bca82822\d1b44d090241270fe83cf1047513f503.png</image_local_path>
<image_local_path>D:\微信\xwechat_files\wxid_goxd63pe66mv32_3c00\temp\RWTemp\2026-11\d8571d9a73d74cad01b77d96bca82822\c04f2df825c80dabb02f63e9d1e2d684.png</image_local_path>
```

</details>

<details><summary>[0251] 2026-11-24 21:45:12 · USER</summary>

```text
你可以自行处理
```

</details>

<details><summary>[0252] 2026-11-24 21:45:18 · USER</summary>

```text
<cb_summary>
Summary of the conversation so far:
The conversation is between an AI agent and a user.
Use this to get up to speed, and continue helping the user as the AI agent.
Some contents may be omitted, indicated by "<omitted />".

<previous_user_message>

读取电脑上的个人ai知识库

</previous_user_message>

<previous_assistant_message>
我先看看电脑上有哪些可能是「个人 AI 知识库」的东西，再确认你想读取哪一份。
</previous_assistant_message>

<previous_tool_call>
Tool: Bash
Arguments: {"command":"ls -la \"C:/Users/hong2/Desktop\" \"C:/Users/hong2/Documents\" \"C:/Users/hong2/Downloads\" 2>/dev/null","description":"列出桌面、文档和下载目录内容"}
<result><omitted /></result>
</previous_tool_call>

<previous_tool_call>
Tool: Bash
Arguments: {"command":"ls -la \"C:/Users/hong2/.workbuddy\" \"C:/Users/hong2/WorkBuddy/2026-11-24-21-24-11\" 2>/dev/null","description":"列出 WorkBuddy 配置与工作区内容"}
<result><omitted /></result>
</previous_tool_call>

<previous_assistant_message>
我看到几个可能的候选，先确认一下具体内容。
</previous_assistant_message>

<previous_tool_call>
Tool: PowerShell
Arguments: {"command":"$sh = New-Object -ComObject WScript.Shell; $lnk = $sh.CreateShortcut(\"C:\\Users\\hong2\\Desktop\\个人 AI 工作台.lnk\"); \"TargetPath: $($lnk.TargetPath)\"; \"Arguments: $($lnk.Arguments)\"; \"WorkingDirectory: $($lnk.WorkingDirectory)\"","description":"解析桌面“个人 AI 工作台”快捷方式目标"}
<result><omitted /></result>
</previous_tool_call>

<previous_tool_call>
Tool: Bash
Arguments: {"command":"find \"C:/Users/hong2/Documents/Obsidian Vault\" -maxdepth 3 -type f | head -80; echo \"---DIRS---\"; find \"C:/Users/hong2/Documents/Obsidian Vault\" -maxdepth 2 -type d | head -40","description":"列出 Obsidian Vault 内的文件与目录"}
<result><omitted /></result>
</previous_tool_call>

<previous_tool_call>
Tool: ToolSearch
Arguments: {"tool_names":["knowledge_search"]}
<result><omitted /></result>
</previous_tool_call>

<previous_assistant_message>
我并行查一下 WorkBuddy 资料库里有没有相关内容，同时看看那个 Obsidian 库的实际内容。
</previous_assistant_message>

<previous_tool_call>
Tool: DeferExecuteTool
Arguments: {"t

> …（本条原文共 59203 字符，为 08:05 上下文压缩摘要，全文见 `docs/handover/20261201-conversation-full.md` 对应时间戳与 `-raw.jsonl`）…
```

</details>

<details><summary>[0365] 2026-11-24 21:55:12 · USER</summary>

```text
你帮我修复
```

</details>

<details><summary>[0534] 2026-11-24 22:23:21 · USER</summary>

```text
修服务器适配12.0
```

</details>

<details><summary>[0535] 2026-11-24 22:23:23 · USER</summary>

```text
<cb_summary>
Summary of the conversation so far:
The conversation is between an AI agent and a user.
Use this to get up to speed, and continue helping the user as the AI agent.
Some contents may be omitted, indicated by "<omitted />".

<previous_user_message>

读取电脑上的个人ai知识库

</previous_user_message>

<previous_assistant_message>
我先看看电脑上有哪些可能是「个人 AI 知识库」的东西，再确认你想读取哪一份。
</previous_assistant_message>

<previous_tool_call>
Tool: Bash
Arguments: {"command":"ls -la \"C:/Users/hong2/Desktop\" \"C:/Users/hong2/Documents\" \"C:/Users/hong2/Downloads\" 2>/dev/null","description":"列出桌面、文档和下载目录内容"}
<result><omitted /></result>
</previous_tool_call>

<previous_tool_call>
Tool: Bash
Arguments: {"command":"ls -la \"C:/Users/hong2/.workbuddy\" \"C:/Users/hong2/WorkBuddy/2026-11-24-21-24-11\" 2>/dev/null","description":"列出 WorkBuddy 配置与工作区内容"}
<result><omitted /></result>
</previous_tool_call>

<previous_assistant_message>
我看到几个可能的候选，先确认一下具体内容。
</previous_assistant_message>

<previous_tool_call>
Tool: PowerShell
Arguments: {"command":"$sh = New-Object -ComObject WScript.Shell; $lnk = $sh.CreateShortcut(\"C:\\Users\\hong2\\Desktop\\个人 AI 工作台.lnk\"); \"TargetPath: $($lnk.TargetPath)\"; \"Arguments: $($lnk.Arguments)\"; \"WorkingDirectory: $($lnk.WorkingDirectory)\"","description":"解析桌面“个人 AI 工作台”快捷方式目标"}
<result><omitted /></result>
</previous_tool_call>

<previous_tool_call>
Tool: Bash
Arguments: {"command":"find \"C:/Users/hong2/Documents/Obsidian Vault\" -maxdepth 3 -type f | head -80; echo \"---DIRS---\"; find \"C:/Users/hong2/Documents/Obsidian Vault\" -maxdepth 2 -type d | head -40","description":"列出 Obsidian Vault 内的文件与目录"}
<result><omitted /></result>
</previous_tool_call>

<previous_tool_call>
Tool: ToolSearch
Arguments: {"tool_names":["knowledge_search"]}
<result><omitted /></result>
</previous_tool_call>

<previous_assistant_message>
我并行查一下 WorkBuddy 资料库里有没有相关内容，同时看看那个 Obsidian 库的实际内容。
</previous_assistant_message>

<previous_tool_call>
Tool: DeferExecuteTool
Arguments: {"t

> …（本条原文共 116565 字符，为 08:05 上下文压缩摘要，全文见 `docs/handover/20261201-conversation-full.md` 对应时间戳与 `-raw.jsonl`）…
```

</details>

<details><summary>[0588] 2026-11-24 22:34:55 · USER</summary>

```text
让服务器适配前端
```

</details>

<details><summary>[0619] 2026-11-25 16:34:19 · USER</summary>

```text
先校对最新的项目进度
```

</details>

<details><summary>[0638] 2026-11-25 16:35:53 · USER</summary>

```text
@"D:\\微信\\xwechat_files\\wxid_goxd63pe66mv32_3c00\\msg\\file\\2026-11\\StudyCheck_交接_廖一涵_论文与AI教学_20261123_2359(2).zip" 补丁包生成时脚本提示：manifest 里后端测试结果是空的，"负责人会按规范退回"。原因是这批只动了前端（不碰 Django），而这台机器没装 Django、基线包也不含 .venv。我没有伪造测试数字，已在交接材料里如实写明。整合进去
```

</details>

<details><summary>[0702] 2026-11-25 16:40:43 · USER</summary>

```text
开始整合
```

</details>

<details><summary>[0703] 2026-11-25 16:40:47 · USER</summary>

```text
<cb_summary>
Summary of the conversation so far:
The conversation is between an AI agent and a user.
Use this to get up to speed, and continue helping the user as the AI agent.
Some contents may be omitted, indicated by "<omitted />".

<previous_user_message>

读取电脑上的个人ai知识库

</previous_user_message>

<previous_assistant_message>
我先看看电脑上有哪些可能是「个人 AI 知识库」的东西，再确认你想读取哪一份。
</previous_assistant_message>

<previous_tool_call>
Tool: Bash
Arguments: {"command":"ls -la \"C:/Users/hong2/Desktop\" \"C:/Users/hong2/Documents\" \"C:/Users/hong2/Downloads\" 2>/dev/null","description":"列出桌面、文档和下载目录内容"}
<result><omitted /></result>
</previous_tool_call>

<previous_tool_call>
Tool: Bash
Arguments: {"command":"ls -la \"C:/Users/hong2/.workbuddy\" \"C:/Users/hong2/WorkBuddy/2026-11-24-21-24-11\" 2>/dev/null","description":"列出 WorkBuddy 配置与工作区内容"}
<result><omitted /></result>
</previous_tool_call>

<previous_assistant_message>
我看到几个可能的候选，先确认一下具体内容。
</previous_assistant_message>

<previous_tool_call>
Tool: PowerShell
Arguments: {"command":"$sh = New-Object -ComObject WScript.Shell; $lnk = $sh.CreateShortcut(\"C:\\Users\\hong2\\Desktop\\个人 AI 工作台.lnk\"); \"TargetPath: $($lnk.TargetPath)\"; \"Arguments: $($lnk.Arguments)\"; \"WorkingDirectory: $($lnk.WorkingDirectory)\"","description":"解析桌面“个人 AI 工作台”快捷方式目标"}
<result><omitted /></result>
</previous_tool_call>

<previous_tool_call>
Tool: Bash
Arguments: {"command":"find \"C:/Users/hong2/Documents/Obsidian Vault\" -maxdepth 3 -type f | head -80; echo \"---DIRS---\"; find \"C:/Users/hong2/Documents/Obsidian Vault\" -maxdepth 2 -type d | head -40","description":"列出 Obsidian Vault 内的文件与目录"}
<result><omitted /></result>
</previous_tool_call>

<previous_tool_call>
Tool: ToolSearch
Arguments: {"tool_names":["knowledge_search"]}
<result><omitted /></result>
</previous_tool_call>

<previous_assistant_message>
我并行查一下 WorkBuddy 资料库里有没有相关内容，同时看看那个 Obsidian 库的实际内容。
</previous_assistant_message>

<previous_tool_call>
Tool: DeferExecuteTool
Arguments: {"t

> …（本条原文共 157332 字符，为 08:05 上下文压缩摘要，全文见 `docs/handover/20261201-conversation-full.md` 对应时间戳与 `-raw.jsonl`）…
```

</details>

<details><summary>[0724] 2026-11-25 16:41:39 · USER</summary>

```text
@"D:/微信/xwechat_files/wxid_goxd63pe66mv32_3c00/temp/RWTemp/2026-11/cea83a30eeccbe60f71c1f6e0b070128/问洪铭浩的问题.md" 帮我回答
```

</details>

<details><summary>[0771] 2026-11-25 16:46:25 · USER</summary>

```text
线上数据库上次建立的怎么样了
```

</details>

<details><summary>[0799] 2026-11-25 16:48:56 · USER</summary>

```text
是上次那套成员共享知识库啊
```

</details>

<details><summary>[0814] 2026-11-25 16:49:31 · USER</summary>

```text
在我本地的的ai知识库找啊
```

</details>

<details><summary>[0862] 2026-11-25 16:52:59 · USER</summary>

```text
<cb_summary>
Summary of the conversation so far:
The conversation is between an AI agent and a user.
Use this to get up to speed, and continue helping the user as the AI agent.
Some contents may be omitted, indicated by "<omitted />".

<previous_user_message>

开始整合

</previous_user_message>

<previous_assistant_message>
我先核对当前工作区状态——上一轮整合的四处改动应该还在，只差提交到 git。
</previous_assistant_message>

<previous_tool_call>
Tool: Bash
Arguments: {"command":"cd /d/Dev/StudyCheck && echo \"=== git status ===\" && git status --short 2>/dev/null && echo \"=== 未提交改动 diff stat ===\" && git diff --stat 2>/dev/null && echo \"=== 最近提交 ===\" && git log --oneline -3 2>/dev/null","description":"检查工作区未提交改动与最近提交"}
<result><omitted /></result>
</previous_tool_call>

<previous_assistant_message>
工作区状态和预期一致：只有两个文件未提交。我审阅一下具体改动内容，确认无误再提交。
</previous_assistant_message>

<previous_tool_call>
Tool: Bash
Arguments: {"command":"cd /d/Dev/StudyCheck && git diff -- CHANGELOG.md \"源码工作区/v0714-independent-20261024/05_文档/20261123_论文学习板块合并与优化.md\" 2>/dev/null","description":"审阅两处未提交改动的具体内容"}
<result><omitted /></result>
</previous_tool_call>

<previous_assistant_message>
改动内容完整准确——收编文档补记了完整的验收口径，CHANGELOG 也记了。现在提交这两处到 git（交接包 zip 按项目约定不进版本库）。
</previous_assistant_message>

<previous_tool_call>
Tool: Bash
Arguments: {"command":"cd /d/Dev/StudyCheck && git add \"CHANGELOG.md\" \"源码工作区/v0714-independent-20261024/05_文档/20261123_论文学习板块合并与优化.md\" && git commit -m \"docs(handoff): 归档廖一涵论文板块交接包并补记 manifest 后端测试为空的验收口径\" 2>&1 | tail -8 && echo \"=== 提交后状态 ===\" && git status --short 2>/dev/null && echo \"=== 最新提交 ===\" && git log --oneline -2 2>/dev/null","description":"提交整合的两处文档改动"}
<result><omitted /></result>
</previous_tool_call>

<previous_assistant_message>
提交成功,工作区已干净。我把这次提交补记到今天的工作日志(append)。
</previous_assistant_message>

<previous_tool_call>
Tool: Read
Arguments: {"file_path":"C:/Users/hong2/WorkBuddy/2026-11-24-21-24-11/.workbuddy/memory/2026-11-25.md"}
<result><omitted /></result>
</previous_tool_call>

<p

> …（本条原文共 29449 字符，为 08:05 上下文压缩摘要，全文见 `docs/handover/20261201-conversation-full.md` 对应时间戳与 `-raw.jsonl`）…
```

</details>

<details><summary>[0863] 2026-11-25 17:01:42 · USER</summary>

```text
将今天的东西都归档知识库
```

</details>

<details><summary>[0864] 2026-11-25 17:01:43 · USER</summary>

```text
<cb_summary>
Summary of the conversation so far:
The conversation is between an AI agent and a user.
Use this to get up to speed, and continue helping the user as the AI agent.
Some contents may be omitted, indicated by "<omitted />".

<previous_user_message>

开始整合

</previous_user_message>

<previous_assistant_message>
我先核对当前工作区状态——上一轮整合的四处改动应该还在，只差提交到 git。
</previous_assistant_message>

<previous_tool_call>
Tool: Bash
Arguments: {"command":"cd /d/Dev/StudyCheck && echo \"=== git status ===\" && git status --short 2>/dev/null && echo \"=== 未提交改动 diff stat ===\" && git diff --stat 2>/dev/null && echo \"=== 最近提交 ===\" && git log --oneline -3 2>/dev/null","description":"检查工作区未提交改动与最近提交"}
<result><omitted /></result>
</previous_tool_call>

<previous_assistant_message>
工作区状态和预期一致：只有两个文件未提交。我审阅一下具体改动内容，确认无误再提交。
</previous_assistant_message>

<previous_tool_call>
Tool: Bash
Arguments: {"command":"cd /d/Dev/StudyCheck && git diff -- CHANGELOG.md \"源码工作区/v0714-independent-20261024/05_文档/20261123_论文学习板块合并与优化.md\" 2>/dev/null","description":"审阅两处未提交改动的具体内容"}
<result><omitted /></result>
</previous_tool_call>

<previous_assistant_message>
改动内容完整准确——收编文档补记了完整的验收口径，CHANGELOG 也记了。现在提交这两处到 git（交接包 zip 按项目约定不进版本库）。
</previous_assistant_message>

<previous_tool_call>
Tool: Bash
Arguments: {"command":"cd /d/Dev/StudyCheck && git add \"CHANGELOG.md\" \"源码工作区/v0714-independent-20261024/05_文档/20261123_论文学习板块合并与优化.md\" && git commit -m \"docs(handoff): 归档廖一涵论文板块交接包并补记 manifest 后端测试为空的验收口径\" 2>&1 | tail -8 && echo \"=== 提交后状态 ===\" && git status --short 2>/dev/null && echo \"=== 最新提交 ===\" && git log --oneline -2 2>/dev/null","description":"提交整合的两处文档改动"}
<result><omitted /></result>
</previous_tool_call>

<previous_assistant_message>
提交成功,工作区已干净。我把这次提交补记到今天的工作日志(append)。
</previous_assistant_message>

<previous_tool_call>
Tool: Read
Arguments: {"file_path":"C:/Users/hong2/WorkBuddy/2026-11-24-21-24-11/.workbuddy/memory/2026-11-25.md"}
<result><omitted /></result>
</previous_tool_call>

<p

> …（本条原文共 29449 字符，为 08:05 上下文压缩摘要，全文见 `docs/handover/20261201-conversation-full.md` 对应时间戳与 `-raw.jsonl`）…
```

</details>

<details><summary>[0866] 2026-11-25 17:01:58 · USER</summary>

```text
继续
```

</details>

<details><summary>[0948] 2026-11-25 22:37:46 · USER</summary>

```text
@"D:\\微信\\xwechat_files\\wxid_goxd63pe66mv32_3c00\\msg\\file\\2026-11\\StudyCheck项目组_项目说明与改进任务书.pdf" @"D:\\微信\\xwechat_files\\wxid_goxd63pe66mv32_3c00\\msg\\file\\2026-11\\StudyCheck_交接说明_冯思语.md" @"D:\\微信\\xwechat_files\\wxid_goxd63pe66mv32_3c00\\msg\\file\\2026-11\\黄恩琪_单独任务书.md" @"D:\\微信\\xwechat_files\\wxid_goxd63pe66mv32_3c00\\msg\\file\\2026-11\\黄君御_单独任务书_视频与MD_20261125.md" @"D:\\微信\\xwechat_files\\wxid_goxd63pe66mv32_3c00\\msg\\file\\2026-11\\廖一涵_单独任务书_论文与AI教学_日志回传与反馈系统_20261125(1).md" 首先读取个人知识库和pdf改进清单，任务我进行了重新分配，除了这四个人以外剩下的活都是我处理，首先判断任务分配如何
```

</details>

<details><summary>[0998] 2026-11-25 22:40:56 · USER</summary>

```text
根据目前每个人的任务分配书，补充成完善的分配，然后也生成我的任务书
```

</details>

<details><summary>[1057] 2026-11-26 13:05:53 · USER</summary>

```text
@"D:/微信/xwechat_files/wxid_goxd63pe66mv32_3c00/msg/file/2026-11/长春理工大学应用光学课程_P001-P004_逐视频作业_100分_StudyCheck导入修正版(1).md" 拿这个测试一下12,1版本
```

</details>

<details><summary>[1058] 2026-11-26 13:06:00 · USER</summary>

```text
<cb_summary>
Summary of the conversation so far:
The conversation is between an AI agent and a user.
Use this to get up to speed, and continue helping the user as the AI agent.
Some contents may be omitted, indicated by "<omitted />".

<previous_user_message>

开始整合

</previous_user_message>

<previous_assistant_message>
我先核对当前工作区状态——上一轮整合的四处改动应该还在，只差提交到 git。
</previous_assistant_message>

<previous_tool_call>
Tool: Bash
Arguments: {"command":"cd /d/Dev/StudyCheck && echo \"=== git status ===\" && git status --short 2>/dev/null && echo \"=== 未提交改动 diff stat ===\" && git diff --stat 2>/dev/null && echo \"=== 最近提交 ===\" && git log --oneline -3 2>/dev/null","description":"检查工作区未提交改动与最近提交"}
<result><omitted /></result>
</previous_tool_call>

<previous_assistant_message>
工作区状态和预期一致：只有两个文件未提交。我审阅一下具体改动内容，确认无误再提交。
</previous_assistant_message>

<previous_tool_call>
Tool: Bash
Arguments: {"command":"cd /d/Dev/StudyCheck && git diff -- CHANGELOG.md \"源码工作区/v0714-independent-20261024/05_文档/20261123_论文学习板块合并与优化.md\" 2>/dev/null","description":"审阅两处未提交改动的具体内容"}
<result><omitted /></result>
</previous_tool_call>

<previous_assistant_message>
改动内容完整准确——收编文档补记了完整的验收口径，CHANGELOG 也记了。现在提交这两处到 git（交接包 zip 按项目约定不进版本库）。
</previous_assistant_message>

<previous_tool_call>
Tool: Bash
Arguments: {"command":"cd /d/Dev/StudyCheck && git add \"CHANGELOG.md\" \"源码工作区/v0714-independent-20261024/05_文档/20261123_论文学习板块合并与优化.md\" && git commit -m \"docs(handoff): 归档廖一涵论文板块交接包并补记 manifest 后端测试为空的验收口径\" 2>&1 | tail -8 && echo \"=== 提交后状态 ===\" && git status --short 2>/dev/null && echo \"=== 最新提交 ===\" && git log --oneline -2 2>/dev/null","description":"提交整合的两处文档改动"}
<result><omitted /></result>
</previous_tool_call>

<previous_assistant_message>
提交成功,工作区已干净。我把这次提交补记到今天的工作日志(append)。
</previous_assistant_message>

<previous_tool_call>
Tool: Read
Arguments: {"file_path":"C:/Users/hong2/WorkBuddy/2026-11-24-21-24-11/.workbuddy/memory/2026-11-25.md"}
<result><omitted /></result>
</previous_tool_call>

<p

> …（本条原文共 63714 字符，为 08:05 上下文压缩摘要，全文见 `docs/handover/20261201-conversation-full.md` 对应时间戳与 `-raw.jsonl`）…
```

</details>

<details><summary>[1184] 2026-11-30 21:35:30 · USER</summary>

```text
读取线上团队知识库
```

</details>

<details><summary>[1200] 2026-11-30 21:35:55 · USER</summary>

```text
我们要开始干活了
```

</details>

<details><summary>[1215] 2026-11-30 21:38:01 · USER</summary>

```text
@image#1:Clipboard_Screenshot.png 这个
<image_local_path>C:\Users\hong2\.workbuddy\clipboard-images\clipboard-2026-11-30T13-38-06-394Z-0fd3da02.png</image_local_path>
```

</details>

<details><summary>[1258] 2026-11-30 21:39:25 · USER</summary>

```text
现在我们开始干活了
```

</details>

<details><summary>[1264] 2026-11-30 21:40:00 · USER</summary>

```text
先读取学习
```

</details>

<details><summary>[1298] 2026-11-30 21:40:58 · USER</summary>

```text
@"D:/微信/xwechat_files/wxid_goxd63pe66mv32_3c00/msg/file/2026-11/MDS_今晚汇总_给洪铭浩_20261130.zip" @"D:/微信/xwechat_files/wxid_goxd63pe66mv32_3c00/msg/file/2026-11/README_先看.md"
```

</details>

<details><summary>[1299] 2026-11-30 21:41:02 · USER</summary>

```text
<cb_summary>
Summary of the conversation so far:
The conversation is between an AI agent and a user.
Use this to get up to speed, and continue helping the user as the AI agent.
Some contents may be omitted, indicated by "<omitted />".

<previous_user_message>

开始整合

</previous_user_message>

<previous_assistant_message>
我先核对当前工作区状态——上一轮整合的四处改动应该还在，只差提交到 git。
</previous_assistant_message>

<previous_tool_call>
Tool: Bash
Arguments: {"command":"cd /d/Dev/StudyCheck && echo \"=== git status ===\" && git status --short 2>/dev/null && echo \"=== 未提交改动 diff stat ===\" && git diff --stat 2>/dev/null && echo \"=== 最近提交 ===\" && git log --oneline -3 2>/dev/null","description":"检查工作区未提交改动与最近提交"}
<result><omitted /></result>
</previous_tool_call>

<previous_assistant_message>
工作区状态和预期一致：只有两个文件未提交。我审阅一下具体改动内容，确认无误再提交。
</previous_assistant_message>

<previous_tool_call>
Tool: Bash
Arguments: {"command":"cd /d/Dev/StudyCheck && git diff -- CHANGELOG.md \"源码工作区/v0714-independent-20261024/05_文档/20261123_论文学习板块合并与优化.md\" 2>/dev/null","description":"审阅两处未提交改动的具体内容"}
<result><omitted /></result>
</previous_tool_call>

<previous_assistant_message>
改动内容完整准确——收编文档补记了完整的验收口径，CHANGELOG 也记了。现在提交这两处到 git（交接包 zip 按项目约定不进版本库）。
</previous_assistant_message>

<previous_tool_call>
Tool: Bash
Arguments: {"command":"cd /d/Dev/StudyCheck && git add \"CHANGELOG.md\" \"源码工作区/v0714-independent-20261024/05_文档/20261123_论文学习板块合并与优化.md\" && git commit -m \"docs(handoff): 归档廖一涵论文板块交接包并补记 manifest 后端测试为空的验收口径\" 2>&1 | tail -8 && echo \"=== 提交后状态 ===\" && git status --short 2>/dev/null && echo \"=== 最新提交 ===\" && git log --oneline -2 2>/dev/null","description":"提交整合的两处文档改动"}
<result><omitted /></result>
</previous_tool_call>

<previous_assistant_message>
提交成功,工作区已干净。我把这次提交补记到今天的工作日志(append)。
</previous_assistant_message>

<previous_tool_call>
Tool: Read
Arguments: {"file_path":"C:/Users/hong2/WorkBuddy/2026-11-24-21-24-11/.workbuddy/memory/2026-11-25.md"}
<result><omitted /></result>
</previous_tool_call>

<p

> …（本条原文共 108083 字符，为 08:05 上下文压缩摘要，全文见 `docs/handover/20261201-conversation-full.md` 对应时间戳与 `-raw.jsonl`）…
```

</details>

<details><summary>[1317] 2026-11-30 21:41:21 · USER</summary>

```text
这是黄君御的交接
```

</details>

<details><summary>[1349] 2026-11-30 21:45:30 · USER</summary>

```text
@"D:/微信/xwechat_files/wxid_goxd63pe66mv32_3c00/msg/file/2026-11/01_洪铭浩_任务书_M1-M9_20261125.md" @"D:/微信/xwechat_files/wxid_goxd63pe66mv32_3c00/msg/file/2026-11/02_廖一涵_任务书_v2_20261125.md" @"D:/微信/xwechat_files/wxid_goxd63pe66mv32_3c00/msg/file/2026-11/03_冯思语_任务书_v2_20261125.md" @"D:/微信/xwechat_files/wxid_goxd63pe66mv32_3c00/msg/file/2026-11/04_黄恩琪_任务书_v2_20261125.md" @"D:/微信/xwechat_files/wxid_goxd63pe66mv32_3c00/msg/file/2026-11/05_黄君御_任务书_v2_20261125.md" @"D:/微信/xwechat_files/wxid_goxd63pe66mv32_3c00/msg/file/2026-11/00_分工总表_20261125.md"，读取学习
```

</details>

<details><summary>[1350] 2026-11-30 21:45:57 · USER</summary>

```text
可以开多agen一起跑
```

</details>

<details><summary>[1376] 2026-11-30 21:48:49 · USER</summary>

```text
六份已全部读全（00 11299B/149行；01 15036B/205行；02 8635B/125行；03 8343B/114行；04 8387B/122行；05 8389B/123行；合计 60089B/838行）。另：05 v2 明写「不动 K1–K6 内容」，K1–K6 验收原文只在同目录《黄君御_单独任务书_视频与MD_20261125.md》（9880B/87行），C 节据该原书摘录。完整版已落盘：`c:\Users\hong2\WorkBuddy\2026-11-24-21-24-11\StudyCheck_六份任务书_结构化摘要_20261130.md`

## A. 分工总表
**板块**：洪=负责人/架构/后端/CI/云/发版（main）；廖=论文＋日志崩溃回传＋反馈（dev/廖一涵）；冯=客户端UI与质量/门禁/矩阵/值班（dev/fengsiyu-ui-quality）；黄恩琪=指标分析/口径/聚合/看板/有效时长（dev/huangenqi-analytics）；黄君御=视频与MD/生成核验替换下发/依赖锁定（dev/黄君御）。

**编号**：洪 M1–M9（SC-01/02/03/04a/04b/05/06/09＋合入发版SC-07）；廖 论文(完成)、L1(完成)、L3、L2、L4、M1a、6问；冯 F1–F9（F1新增/F2=SC-08/F3新增/F4新增/F5=SC-21/F6=SC-22/F7=SC-24/F8=SC-25/F9合入配合）；黄恩琪 H1–H4（H4已砍）、SC-31/33/34；黄君御 K1–K6（K4并入）、SC-45、SC-42、6问。

**工时（20工作日窗口）**：洪31（M1 2＋M2 2＋M3 3＋M4 2＋M5 4＋M6 5＋M7 2＋M8 5＋M9 6，超载1.55倍）；廖10.5（L3 4＋L2 2＋L4 1.5＋M1a 3；6问0.5另计→11，原文两处口径不一致）；冯8（F5 1＋F6 2＋F7 2＋F8 1＋F9 2）；黄恩琪15（H1 2＋H2 4＋H3 2＋SC-31 1＋SC-33 4＋SC-34 2）；黄君御15.5（K1 2＋K2 2＋K3 4＋K5 1.5＋K6 2.5＋SC-42 1＋SC-45 2＋6问0.5）。全员约80。黄原书口径：K1 3＋K2 2＋K3 4＋K4 2＋K5 4＋K6 2.5=17.5，精简12。

**本期移出**：SC-14(廖)、SC-15(洪)、SC-32/SC-35(黄恩琪)、SC-43(黄君御)、SC-44(仅留埋点)、M1b(廖)、K4独立抽象(并入K1/K3)、H4已砍。建议移出：SC-05 5天推0.14.0（→26人日）、M8第2段测试服延后（只做备份+告警1.5天→22.5）。

**关键路径**：L1→L3→黄H2→黄君御K3→K6；L2与L3并行；洪只读端点→黄H1→冯样式→按时率KPI；洪SC-03→黄君御SC-42→MD体检进CI；洪SC-02→冯SC-22→0.13.0；黄君御SC-45→洪CI。结论原文「L3是整条链的起点」，故L3先于L2（L3不依赖L2崩溃包）。

**合入顺序**：廖(b95eb2f/2692283)→黄恩琪9补丁→冯7补丁(逐文件去重、不得整包覆盖)→黄君御(K1/K2/K3接入主项目后)。三冲突：4文件双改(analytics/selectors/models/urls，保留黄纯函数签名)；迁移0019可用(最大0018)；基线统一b12cb5f(v0.12.1真正发布=fe16ef1；冯3549b9fd、黄11ef3db8不作数)。

**待洪拍板（5+1）**：①上报不带姓名学校，统一student_id；②先黄后冯；③全改b12cb5f、冯重跑git am；④M1b移出、已修复不对学生展示；⑤K5覆盖单学生请假、推送人工确认；⑥(黄书§五独有)3份receiver副本不同步w05-r1、收敛到1份活源。另D1上午须回黄恩琪12问字段口径。

## B. 逐人要点（验收原文摘要）
**洪**：M1 旧三令牌全401(附curl)/gitleaks 0/无*.db logs *.bak/示例CSV无真名；M2 改错版本退出码非0＋干净机热更新成功(补便携包地址→冯588项全绿)；M3 故意失败测试PR红不可合并、单次≤20min；M4 黄真实数据联调、空分母返「未设置」、撞车返needs_manual_match；M5 10次同异常1指纹计10/429/401/413/教师403/≥8测试；M6 A令牌写B名仍归A、撤设备401；M7 DEBUG=False且缺SECRET_KEY拒启、check --deploy无高危、50并发无locked；M8

> …（本条原文共 6016 字符，为 08:05 上下文压缩摘要，全文见 `docs/handover/20261201-conversation-full.md` 对应时间戳与 `-raw.jsonl`）…
```

</details>

<details><summary>[1392] 2026-11-30 21:49:52 · USER</summary>

```text
@"D:\\微信\\xwechat_files\\wxid_goxd63pe66mv32_3c00\\msg\\file\\2026-11\\StudyCheck_冯思语_本对话全部工作汇总_20261130.zip" @"D:\\微信\\xwechat_files\\wxid_goxd63pe66mv32_3c00\\msg\\file\\2026-11\\今晚全部工作汇总汇报_冯思语_20261130.md"
```

</details>

<details><summary>[1393] 2026-11-30 21:50:05 · USER</summary>

```text
继续先汇总，再学习
```

</details>

<details><summary>[1410] 2026-11-30 21:52:26 · USER</summary>

```text
K3/H2 对齐声明已逐条读完源码并实跑复核。全程只读：原件 md_studio 未改动（统一 PYTHONDONTWRITEBYTECODE=1），实跑在 _verify_mds 内进行，其 md_repair.py 与原件 md5 完全一致（79f3a540…）。

========== A. 六条自述逐条判定 ==========

1) 三元定位（assignment_id + 旧 bvid + 整数 p）——【成立】
   - 绑定 assignment：md_repair.py:137-141，工程无 assignment_id 直接报错。
   - p 必须是整数且非 bool：md_repair.py:162-163。
   - 清单 assignment_id 必须与工程一致：md_repair.py:157-161。
   - 三元组只用于去重 identity=(assignment_id, bvid, p)：md_repair.py:170。
   - 真正定位：md_repair.py:174-175，key=stable_video_key(".../{bvid}/?p={part}")，再查 :142-148 建立的 locations（key 同样由工程 episode URL 的 bvid+p 生成，core.py:134-139 的 stable_video_key 只认 bvid+?p=）。
   - group_id / course 无定位残留：grep 全目录，md_repair.py 中 group_id 仅 :177（evidence 透传）、:247（CSV 表头）；course 仅 :178/:230（展示）、:248（CSV），另 :64-98 用 course.source_bvids 只是"候选搜索源"，不参与任务定位。

2) 字段保留、first_seen_at 移除、统一用 p ——【成立（有 1 处口径需说明）】
   - evidence 保留 group_id/course/reason_code/affected_students/first_seen/last_seen/sample_event_ids：md_repair.py:176-183；CSV 同步落到 :247-251。
   - first_seen_at：`grep -rn first_seen_at` 整个 md_studio（含 tests、tools、README）0 命中，确已清除。
   - 集号统一 p：清单读取只用 failure["p"]（:167），无 "part" 输入键。
   - 口径说明：工程内部仍存在 episode 序号（:193 等）且 CSV 同时有 episode 与 p 两列（:247-248）。二者语义不同（集顺序 vs 分P），但若对外宣称"统一用 p"，严格说只在 H2 清单/结果契约层成立。

3) 原因码白名单三个，synthetic 仅模拟脚本放行 ——【成立（代码层）】
   - 白名单定义 md_repair.py:21：frozenset{"invalid_video_link","video_unavailable","non_video_direct_link"}。
   - 校验 md_repair.py:155：not in 白名单 且 not (allow_synthetic_reason_codes and =="synthetic_wrong_part") → 抛错。
   - 默认值 False：md_repair.py:134。
   - 正式 CLI 不放行：main() :267-269 只传 assignment_id，不传该开关。
   - 只有 tools/run_k3_acceptance.py:52 与 :60 显式传 True；tests/test_md_repair.py:133-135 反而是"不传开关时必须拒绝"的断言，且已实测通过。
   - 结论：正式代码路径不可能放行 synthetic，判断依据是"默认 False + CLI 不传"。

4) 输出候选已验证/需人工并带回旧链、新链、结果、依据 ——【成立（需人工行 new_url 为空串）】
   - 候选行：:212-216，status="候选已验证"、processing_result="candidate_staged_locally"，含 old_url/new_url/source/reason/question_sha256_before|after。
   - 需人工行：:185-187、:193-195、:200-2

> …（本条原文共 7682 字符，为 08:05 上下文压缩摘要，全文见 `docs/handover/20261201-conversation-full.md` 对应时间戳与 `-raw.jsonl`）…
```

</details>

<details><summary>[1411] 2026-11-30 21:52:26 · USER</summary>

```text
数据核验完成（只读，未改动任何文件）。结论一句话：**文件之间自洽、哈希完整、单集 MD 确实能过官方校验器；但这批"验收"对三个正式原因码的覆盖是 0/3，3+2 的分布是 harness 自己构造出来的，不能作为修复能力的证据。**

---

## A. 数据自洽性：【自洽】

逐项证据：

1. **模拟H2清单.json**：`items` 共 **5 条**，全部 `assignment_id=assignment-k3-synthetic`、`group_id=group-k3-synthetic`、`bvid=BV1i54y1m7tw`、`affected_students=0`、`reason_code=synthetic_wrong_part`。p 号依次 **100 / 101 / 102 / 103 / 104**，与 `sample_event_ids` 的 synthetic-event-1..5 一一对应，无重复、无缺号。

2. **验收结果.json**：`batch_repaired=3`、`batch_manual=2`、`batch_md_emitted=false`。

3. **五条批量验收/result.json**：`changes` 长度 = **3**，`manual` 长度 = **2**，`comparison` 长度 = **5**。与 A-2 的 3/2 完全吻合。

4. **五条批量验收/修复前后对照表.csv**：**5 行数据 + 1 行表头，21 列**。我用脚本把 CSV 每一行与 `result.json.comparison` 逐字段比对（21 字段 × 5 行），**0 处差异**。列名与 `md_repair.py:247-251` 的 `fieldnames` 完全一致；manual 行的 `new_url/old_duration/new_duration/source/question_sha256_*` 留空，与 JSON 中缺键/空值一致。utf-8-sig BOM 正常。

5. **五条批量验收/需人工清单.json**：2 条，p=103/104，与 CSV 第 4/5 行一致。

6. **全修复单集/result.json**：`changes`=1、`manual`=[]，且 `需人工清单.json` 内容为 `[]`（2 字节），一致。

7. **哈希**：`SHA256SUMS.txt` 共 96 条，我用 Python 逐条复算，**96/96 全部命中，0 缺件、0 篡改**。

结论：**包内 JSON / CSV / JSONL 之间没有互相矛盾的数字**。问题不在自洽性，在覆盖面（见 B）。

---

## B. 5 条样本的实际覆盖度（关键判断）

**修好了 3 条（p=100→1、101→2、102→3），2 条走人工（p=103、104）。**

但必须看清这 3 条是怎么来的——`02_相关源码/md_studio/tools/run_k3_acceptance.py` 里写死了构造方式：

- `:36-38` 把前 5 集的 URL 直接改写成 `?p={99+index}`，**标题、时长、题面一个字没动**；
- `:39-40` 第 4、5 集（index>3）的 `title` 被改成 **"K3验收不存在的题名4/5"**；
- `:74-77` 直接把 `batch_repaired==3 and batch_manual==2` 写成返回值断言。

也就是说：**"3 条修好"是"把 p 号改错再改回来"，"2 条人工"是"我们主动把标题改坏让它匹配不上"**。这不是真实 H2 场景，是自证式构造。

**reason_code 覆盖：0/3。**
- 正式白名单只有三个：`invalid_video_link`、`video_unavailable`、`non_video_direct_link`（`md_repair.py:22` 的 `H2_REASON_CODES`）。
- 本批 5 条 **全部是 `synthetic_wrong_part`**，它在 `md_repair.py:155` 被显式豁免：`not (allow_synthetic_reason_codes and reason_code == "synthetic_wrong_part")` → 抛错的。`run_k3_acceptance.py:52/60` 传的就是 `allow_synthetic_reason_codes=True`。
- **明确判断：这批"验收"没有覆盖三个正式原因码中的任何一个

> …（本条原文共 7183 字符，为 08:05 上下文压缩摘要，全文见 `docs/handover/20261201-conversation-full.md` 对应时间戳与 `-raw.jsonl`）…
```

</details>

<details><summary>[1427] 2026-11-30 21:53:45 · USER</summary>

```text
@"C:\\Users\\hong2\\Desktop\\StudyCheck_任务推进汇总_20261130.zip" 洪铭浩的交接
```

</details>

<details><summary>[1455] 2026-11-30 21:56:43 · USER</summary>

```text
继续处理
```

</details>

<details><summary>[1498] 2026-11-30 22:01:25 · USER</summary>

```text
@"D:/微信/xwechat_files/wxid_goxd63pe66mv32_3c00/msg/file/2026-11/StudyCheck_交接_廖一涵_论文与AI教学、日志_20261130_1236.zip" 1. **上报隐私口径**：错误回传能不能带学生姓名、学校？任务书 v2 里你的倾向是"不带、统一用 student_id，姓名仅后台可选展示"，但标了"待正式拍板"。请给一句正式结论，我按它定字段。
2. **机器标识**：用匿名机器 ID（本地生成 UUID 落盘，卸载/清数据即失效）还是设备指纹？我倾向匿名机器 ID，因为设备指纹采集硬件信息、隐私更重，且和上一条"不带姓名学校"的口径一致。请拍板。
3. **L3 接口契约文档落点**：任务书要求"接口契约先写成 `docs/client_errors_api.md` 再动代码"，但包内 `docs/` 是禁改目录。请确认这份契约文档写到哪个执行副本/路径，是否豁免禁改。
4. **发版门禁的后端测试**：本批已补装 Django 5.2.17 并真实补跑，`Ran 523 / failures 1 / skipped 1`。唯一失败是 `update_manifest.json` 的 `portable_url` 为空，属基线已知、且是禁改文件，我没有改它刷绿。请确认这个数字是否算达标、能否进 0.13.0。
5. **学生端"已修复"状态**：任务书 v2 写本期不展示、M1b 再做。确认一下本期仍然不做，对吗？，廖一涵交接
```

</details>

<details><summary>[1514] 2026-11-30 22:01:56 · USER</summary>

```text
# 冯思语 2026-11-30 交接包审核报告（只读，未改任何文件）

包路径：`fy_1130/StudyCheck_冯思语_本对话全部工作汇总_20261130/`，共 207 个文件。`sha256sum -c SHA256SUMS.txt` → **205/205 全部 OK，0 个篡改**（205 是清单条目数，另 2 个为 SHA256SUMS.txt 和 打包清单.json 自身）。

**一句话结论：账目（69=54+22−7）完全对得上，测试数字 4 个有原始输出、1 个（18 项）没有；但"基线 3549b9f"和"F9 预演完成"两条与我方项目记录直接冲突，且她的 index.html 缺整个论文板块，整文件采用会回退功能。**

---

## A. F1–F9 状态表（据 `01_任务进度/任务进度与缺项计划.md` 原文，未美化）

| 任务 | 她的自称状态 | 交付物 | 缺什么 | 补齐条件 |
|---|---|---|---|---|
| F1 个人截止 | 源码已交付待验收，迁移0019 | 原七补丁；04 四项验收报告 | 正式主干迁移、教师→学生实机全链路 | 主干合入 + 实机走查 |
| F2 升级恢复 | 源码及真实子进程用例通过 | 原七补丁；03 原测试证据 | 冻结程序、首次旧启动器交付、数据兼容验证 | 旧启动器场景实机 |
| F3 画质 | 本机真实测试源下载验证 | 原七补丁视频源文件 | 问题设备/原平台/账号复测；旧文件不会自动变高清 | 真实设备复测 |
| F4 狗狗分析 | 隔离接口及 UI 验证 | insights/on_time 源文件；截图 | 正式统计联调；与负责人 M4 同名端点协调 | 黄恩琪正式口径接入 |
| F5 发版门禁 | **文档完成** | docs/release_gate.md、docs/smoke_checklist.md | 另一成员独立复跑 ≤15 分钟、真人签字 | 独立成员执行 |
| F6 干净机 | **工具完成，实际矩阵全部阻塞** | quality/quality_gate.py、docs/matrix_testing.md、66 格阻塞 json | 六环境候选安装/升级实测 | 六快照 + 候选包 |
| F7 错误反馈 UI | 本地链路、三宽截图通过 | support_feedback.py、support.js/css、test_support_feedback.py | 廖一涵正式通道/日志关联、2 名学生试用 | 正式接口 + 真人 |
| F8 值班 | **制度拟定** | oncall.md、oncall_roster.csv、weekly_template | 本人确认、正式看板接入、连续两周实跑 | 人员确认 + 两周运行 |
| F9 合入配合 | **"分发基线预演和 65 项回归通过"** | 03/F9 输出、docs/integration_f9.md | 负责人主干整合、M4 同名接口契约核对 | **须从 b12cb5f 重跑（她没做，见 G）** |

判断：F5/F6/F8/F9 的"完成"都是"文档/工具完成"，01 原文自认"文档完成""工具完成""制度拟定"，没有把未执行写成通过——这一点是诚实的。

---

## B. 文件账目（精确重算，不采用她的数字）

| 项 | 实测 | 结论 |
|---|---|---|
| `累计69文件清单.csv` | 70 行 = 1 表头 + **69 条**，无重复 | ✅ |
| `累计69文件清单.json` | **69 条**，无重复 | ✅ |
| CSV vs JSON 集合 | 差集双向为空，path/bytes/sha256 逐条一致 | ✅ 完全自洽 |
| 7 个 patch 的 `diff --git` 并集 | **54 个文件**（9+18+9+4+11+1+4，去重后 54） | ✅ 与 `collector.txt`"改动文件 54 个"一致 |
| `补丁预演.txt` 的 `git diff --name-only` | **54 行**，与 patch 并集逐项相等 | ✅ |
| 本轮增量 `逐文件变更清单.csv` / `审阅清单.json` / diff | 三者均 **22 个文件**，逐条一致 | ✅ |
| 增量 ∩ 原七补丁 | **7 个重叠**：CHANGELOG.md、HANDOVER.md、PROJECT_STATE.md、03_前端/storage/path_context.py、03_前端/web_desktop_app.py、web_ui_pr

> …（本条原文共 9830 字符，为 08:05 上下文压缩摘要，全文见 `docs/handover/20261201-conversation-full.md` 对应时间戳与 `-raw.jsonl`）…
```

</details>

<details><summary>[1518] 2026-11-30 22:03:02 · USER</summary>

```text
[Framework Auto-Notification]
Teammate "general-purpose-4" completed successfully.
Task: 核冯思语交接包
Duration: 11m 38s
```

</details>

<details><summary>[1526] 2026-11-30 22:04:22 · USER</summary>

```text
继续跑多agen，提高速度效率
```

</details>

<details><summary>[1528] 2026-11-30 22:04:47 · USER</summary>

```text

```

</details>

<details><summary>[1565] 2026-11-30 22:07:10 · USER</summary>

```text
《H2 待修复视频清单契约 v1》草案已交付，10 章 + 附录 A 全部齐备。

文件：`D:\Dev\StudyCheck\文件库\板块交付\20261130_汇总\draft_H2清单契约_v1.md`（27.8 KB，UTF-8 无 BOM，LF，0 个 CRLF）

已按代码逐键核对（md_repair.py 全文件读毕），4 个 json 块全部 json.loads 通过，示例 3 条覆盖三种原因码，13 字段齐备、无 first_seen_at、p 为 int、三元定位唯一。

## 三个必须先告诉你的核实结论

**1. 硬冲突（阻塞）：你定的"多原因码拆成多条"与 K3 代码不兼容。**
`md_repair.py:170-173` 对重复 `(assignment_id,bvid,p)` 直接 `raise ValueError(f"清单重复")`，是整批拒绝，不是聚合。同集拆条 → H2 一交真实数据 K3 整体失败。
草案 §5 已改为 **"主因 + reason_codes_extra 数组"**，同 identity 全局唯一，零代码改动可上线；跨集仍可拆。优先级 `video_unavailable > non_video_direct_link > invalid_video_link`。此为拍板项 1。

**2. 静默修错集风险（你没提到，但最危险）：** K3 **根本不读**清单里的 `old_url` / `duration_seconds`，它用工程内 `episode["url"]` 和 `duration` 反推（md_repair.py:92-93）。若 H2 基于旧快照、工程已被人改过，K3 会把 A 集候选写进 B 集，且 `stable_video_key` 校验全部通过、无任何告警。这是全契约唯一"错修且无人发现"的路径。建议 K3 加 `old_url` 一致性断言（需改码，故列拍板项 3）。

**3. K3 还读了一个你们没列的字段：`other_bvids`**（md_repair.py:69-72，条目级数组，喂 `_sources` 候选源池）。不登记则生产方不输出、跨 BV 能力白丢；已登记为可选字段。另外实测：`queue_kind`/`generated_at`/`source` K3 完全不校验（只校验 schema+items），所以"软件问题不混排"在代码层没有强制力，误投会以"bvid 解析失败"报错——建议 K3 补 `queue_kind != "video"` 显式拒绝。

## 你 6 个问题的答案

1. **11 字段不够**：定稿 13 个 = 原 11 个 + `old_url` + `duration_seconds`。第 11 个补的是 `uploader`（K3:99 依赖，空串时同 UP 主分支静默跳过）。
2. **K6 补丁键**：确认需要，已进 items 必填。但注意 K3 不读这两个键（见结论 2），它们是 K6 专用。
3. **status 回写**：表 `h2_video_repair_queue`（以 `source.h2_table` 为准），主键三元组，字段名 `status`，取值 6 值；K3 仅可写 `staged`/`manual_required`，`published` 仅 K6 下发+验证后可写；唯一写入口是 K6 的回写服务，H2 库对 K3 只读。附状态机合法迁移图（禁 pending→published、禁 staged→published、禁 published→staged）。
4. **多原因码**：见结论 1，改为"主因+数组"。
5. **置信度**：判定用 `high/medium/low` 枚举，不用浮点。理由：K3 的 `_candidate` 本质是"恰好 1 个同名同长则出候选"的二值判定，无分数参与决策；给浮点等于给不存在的精度编刻度，且下游必然写 `if confidence > 0.8` 把工程判据误读成统计阈值。将来要排序再加 `confidence_score` 且明确不参与自动决策。
6. **软件/视频混排**：确认不混排，独立 schema `studycheck.software_repair_queue.v1`，顶层 `queue_kind` 仅作路由。

## 拍板项（§10，各含建议+理由+代价）

1. 多原因码表达（阻塞，见上）
2. `uploader` 缺失是否阻断投递 → 建议不阻断，必填但允许空串；代价是跨 BV 兜底失效、落 manual_required 概率上升
3. `old_url` 一致性断言 → 建议加，消灭静默修错集

## 附录 A 另列 7 条代码与契约的实际差异

A1 other_bvids 未登记 / A2 不读 old_url 与 duration_seconds / A3 条目级 course 仅透传、输出用顶层 course / A4 重复 identity 抛错 / A5 顶层三字段零校验 / A6 `synthetic_wrong_part` 是测试专用隐藏分支，须明文禁止进正式队列 / A7 K3 输出对照表 CSV 用 utf-8-sig 带 BOM，与本文档"无 BOM"相反（仅影响输出物）。

## 一条产品级提醒（写进附录末尾）

`md_repair.py:223`：`changes` 与 `manual` 同时非空时不产出 MD，即**清单里混 1 条需人工的条目就会拖垮整批自动化**。建议 H2 按 reason_code 分批投递，把 `video_unavailable`/`non_video_direct_link` 与 `invalid_video_link` 分开成批。

未改动任何源码，未触碰 mds_1130。等拍板后我可直接转成正式版 `docs/h2_repair_queue_contract.md`。
```

</details>

<details><summary>[1566] 2026-11-30 22:07:15 · USER</summary>

```text
上报可以带学校姓名等，方便定位问题，机器标识也要带上
```

</details>

<details><summary>[1591] 2026-11-30 22:08:53 · USER</summary>

```text
@"D:\\微信\\xwechat_files\\wxid_goxd63pe66mv32_3c00\\msg\\file\\2026-11\\StudyCheck_黄恩琪_源码与交付_20261130.zip"
```

</details>

<details><summary>[1603] 2026-11-30 22:09:25 · USER</summary>

```text
正式版已落到 `D:\Dev\StudyCheck\docs\h2_repair_queue_contract.md`，新建文件，未覆盖 docs/ 下任何已有内容（cloud.md、交付包生成规范.md 未动）。

## 交付核验（你要求的四项）

- **字节数**：37,884 B（23,060 字符 / 600 行），UTF-8 无 BOM，0 个 CRLF，全 LF
- **JSON 块**：6 个，全部 `json.loads` 通过（106 / 121 / 144 / 2158 / 157 / 220 B）。示例体 3 条，三元定位唯一，13 核心字段齐备，无 `first_seen_at`，`reason_codes_extra` 均为数组，`queue_kind=video`，`schema` 与 `contract_version` 同值。§5.4 正例（单对象带 extra）/ 反例（被拒收的两行）也都是合法 JSON
- **章节**：§1 契约版本与适用范围 · §2 顶层结构 · §3 items[] 字段表 · §4 原因码 · §5 多原因码处理 · §6 状态回写 · §7 置信度 · §8 编码、文件与自检 · §9 投递建议（分批） · §10 向后兼容 · §11 K3 改码清单 · 附录 A 差异清单（共 12 个 ## 标题）
- **§11 改码项**：**7 条**（P0 三条、P1 四条）

## 头部信息

版本 `contract_version: "studycheck.video_repair_queue.v1"`；状态"已由负责人拍板定稿，2026-11-30"；生效范围写明"H2 → K3 单向输入，不含回写"；并加了一句"此前口头约定、各侧自拟字段表、草案一律失效"。

## 七条拍板如何落进正文

1. **多原因码**：§5.1 写成四条硬约束（主因唯一 / extra 可为空数组不得 null / 同 identity 只允许一条、违反整份拒收 / 跨集可拆）。§5.3 专门论证"为什么不做同集拆条"，用的全是规范理由（三元定位即条目身份，两行会让状态机出现"半 published 半 manual_required"的不可判定态；拆条无信息增益；聚合属 H2 职责）。**没有一句"因为代码改不动"**。优先级 `video_unavailable > non_video_direct_link > invalid_video_link` 写死在 §5.2。
2. **uploader**：§3.1 表内写"允许空串但键不得省略"，§3.5 单列一节"必填、容错、但禁止静默"，明确要求 K3 写 `uploader_missing: true` 并降级，并给了"静默跳过会让命中率无声下降、排障只能翻 H2 原始数据"的因果链。
3. **old_url**：§3.6 定为契约级硬约束，逐字节一致；不一致 → 拒绝该条 / `manual_required` / 内部原因 `url_mismatch` / 严禁按工程值静默修正。补了一句边界：`url_mismatch` 只出现在 K3 输出的 reason 旁注里，**不写入 H2 的 reason_code 列**，H2 三码不变。
4. **queue_kind**：§2.2 单独成节，"取值域只有一个值"，并明确禁止以 `bvid 解析失败` 这类间接报错失败——理由写成排障方向被带偏。
5. **other_bvids**：§3.2 登记为可选 `array<string>`，缺省 `[]`，并写了你要求的那句"不提供即等于放弃跨 BV 兜底能力"（同时出现在 §11 #4 的对接话术里）。
6. **分批投递**：独立成 §9，A 批 invalid_video_link / B 批 unavailable＋non_video_direct_link，原因指向 `md_repair.py:223` 的 `if changes and not manual:`，并明确标注"强烈建议、非硬约束、后续 #5 改完即取消"。
7. **BOM 分列**：§8.1 用两行表格分开写——输入清单 UTF-8 无 BOM + LF；K3 输出 CSV `utf-8-sig` 带 BOM，并写明"刻意如此，不是缺陷，别当违规"，输入侧理由给了 `Unexpected UTF-8 BOM (decode using utf-8-sig)` 且"报错指向第 1 行第 1 列，看起来像空文件"。

## §11 七条（每条含 改什么/为什么/不改的后果/优先级/备注，可直接发黄君御）

| # | 内容 | 位置与量级 | 优先级 |
|---|---|---|---|
| 1 | `old_url` 逐字节断言，不一致转 manual、记 `url_mismatch` | `repair_project` L175→L191 之间插 8–12 行 | **P0** |
| 2 | 重复 identity 保留整份拒收，但错误信息指认"第 7 条与第 3 条相同"（`seen` 改 dict 存下标） | L170-173，4–6 行 | P1 |
| 3 | 显式校验 `queue_kind == "video"` | L135 后 3 行 | **P0** |
| 4 | `other_bvids` 已实现（L69-72），只需补正式数据覆盖测试 + 非法 BV 的 debug 日志 | `_sources`，0–3 行 | P1 |
| 5 | 逐条产出：`if changes and not manual` → `changes` 非空即产出，加 `md_scope: "partial"` | `repair_project` L220-236 + `write_result` L239-257，15–25 行 | P1 |
| 6 | 删除 `allow_synthetic_reason_codes` 参数与 L155 分支，正式入口不留后门 | L132-134 + L155，4 行（+测试 fixture） | **P0** |
| 7 | `uploader_missing` 显式标记 + reason 文本说明放弃同 UP 主 | `_candidate` L99-101 + evidence L176-183，5–8 行 | P1 |

第 7 条是你"至少包含"之外我补的——拍板 2 要求的运行时行为没有对应改码项就是纸面约束，所以单列。

两条额外提醒已写进 #5 与 #2 的备注：**#5 是唯一改变对外行为的一条**（涉及"部分成功"语义、`main()` 返回码 L274、既有测试断言），建议单独一个提交；**#2 明确写"不要改成自动去重"**，身份唯一是生产方责任，消费方去重会掩盖 H2 聚合缺陷。

## 附录 A

7 条差异全部保留，状态列逐条标注：A1→§11 #4(P1)、A2→§11 #1(P0) 且注明 `duration_seconds` 由 K6 消费故"仅记录"、A3/A7→仅记录（A7 注明属刻意设计非缺陷）、A4→§11 #2(P1) 且注明"拒收行为保留"、A5→§11 #3(P0)、A6→§11 #6(P0)。末尾保留 `p` 布尔排除与 L223 全批转人工两条注意事项。

## 一件我擅自动手的收尾

`文件库/板块交付/20261130_汇总/draft_H2清单契约_v1.md` 顶部加了一行作废声明，指向正式版路径、列出五处主要差异、写明"不得再作为实现依据"。理由是两份都在流通迟早出事。如果你不希望草案留痕，我可以删掉那行。草案本体未改其他内容，仍 28,253 B / 无 BOM / 无 CRLF。

未改动任何源码，mds_1130 未触碰。需要我把 §11 单独导一份给黄君御的 markdown（去掉契约正文）吗？
```

</details>

<details><summary>[1620] 2026-11-30 22:10:49 · USER</summary>

```text
首先先汇总归纳各个人的完成，归纳测试汇总好 @"D:/微信/xwechat_files/wxid_goxd63pe66mv32_3c00/msg/file/2026-11/01_洪铭浩_任务书_M1-M9_20261125.md" @"D:/微信/xwechat_files/wxid_goxd63pe66mv32_3c00/msg/file/2026-11/02_廖一涵_任务书_v2_20261125.md" @"D:/微信/xwechat_files/wxid_goxd63pe66mv32_3c00/msg/file/2026-11/03_冯思语_任务书_v2_20261125.md" @"D:/微信/xwechat_files/wxid_goxd63pe66mv32_3c00/msg/file/2026-11/04_黄恩琪_任务书_v2_20261125.md" @"D:/微信/xwechat_files/wxid_goxd63pe66mv32_3c00/msg/file/2026-11/05_黄君御_任务书_v2_20261125.md" @"D:/微信/xwechat_files/wxid_goxd63pe66mv32_3c00/msg/file/2026-11/00_分工总表_20261125.md" 根据这些任务书，看看大家完成的情况，量化一下百分比
```

</details>

<details><summary>[1645] 2026-11-30 22:12:52 · USER</summary>

```text
不算做合入的，就算做独立开发情况
```

</details>

<details><summary>[1650] 2026-11-30 22:13:20 · USER</summary>

```text
M2 查清了，结论和任务书/Muse 记录里的判断**不一样**，报告已写到：
`D:\Dev\StudyCheck\文件库\板块交付\20261130_汇总\M2现状与转绿方案_20261130.md`

## 一句话结论
M2 的代码、单测、仓库清单、线上清单、服务器产物**全都做完了，而且填的是真实 0.12.1 便携包**。红的唯一原因是 **main 分支上没有 M2 那个提交 `e9ab442`**；从 main 或从 main 拉出来的分支（playback）跑全量就必红这一条。

## 硬证据
1. `git rev-parse main 'e9ab442^'` 两次都是 `ab906f3` —— **M2 提交的父提交就是 main 顶端**，所以 cherry-pick 到 main 零冲突。
2. `git rev-list --left-right --count main...HEAD` = `0  19`，main 无独有提交，纯落后。
3. 当前分支实跑：`Ran 2 tests … OK`；`D:\Dev\StudyCheck-playback`（从 main 拉出）实跑：`FAIL … line 122 AssertionError: '' is not true : 清单未配置便携包地址` —— 与廖 523 / 冯 588 报的是同一条。
4. 清单里的 `portable_sha256=1ff2fe11…845`、`portable_size_bytes=178806232` 与本地 `release安装包/StudyCheck-v0.12.1-portable.zip` 实算**逐位一致**。
5. 服务器（已连上 cloud-prod，只读）`/opt/studycheck-updates/`：便携包 171M、sha 一致；线上 `update_manifest.json` **早就带 portable_url**（mtime 11-26 14:37），公网 HEAD 返回 `HTTP/2 200 content-type: application/zip`。

## 最小改动（0.25 人日，不用写代码）
注意当前 `D:\Dev\StudyCheck` 有 9 个 Muse 未提交改动、且与 main 有差异，**不能就地切 main**。用干净工作树：
```
git worktree add -b m2-merge D:/Dev/StudyCheck-m2 main
cd D:/Dev/StudyCheck-m2 && git cherry-pick e9ab442     # 4 files, +446/-1，0 冲突
```
然后两边全量复跑即 0 failures。playback 分支同样 `git cherry-pick e9ab442`。

## 测试到底要什么（第 107–124 行）
只有 8 条断言：文件存在 / version `\d+\.\d+\.\d+` / download_url·fallback_url·file_name·changelog 非空 / sha256 64 hex / file_size_bytes>0 / **portable_url 非空（唯一失败点）** / portable_sha256 64 hex / portable_size_bytes>0。**不校验 URL 可达性、不校验 sha 与真实文件**，所以假值也能骗绿 —— 但这次是真值，无需讨论造假。

## 风险（明确回答）
填上不会让 0.12.1 用户触发下载：`is_channel_newer("0.12.1",...,"0.12.1")=false`。客户端 `web_desktop_app.py:1820`：便携包任一环节失败（含 URL 死链、sha 不符）都 `ValueError` → 回落安装包流程，不动 `current.json`，学生不会被锁死；死链最坏代价是 2 源 ×30s 超时。

## 需要你/铭浩拍板的治理问题
线上清单在 **11-26 14:37** 就被加了便携包字段（早于 14:43 冻结令 6 分钟），也就是说"上线"其实已发生，0.12.0 客户端此刻起会走热更新。追认或回滚（`cp update_manifest.json.bak-20261126-m2 …`）由铭浩定；**回滚与否不影响这条测试**（测试读仓库文件，不读线上）。

## 工作量 / 0.13.0
- 转绿：0.25 人日，今天就能做，不依赖 0.13.0。
- 任务书剩的"干净机从 0.12.0 热更新到 stage=ready"是**发版动作**（需 0.13.0 产物 + 干净机，0.5 人日），不是 M2 欠账：0.12.1 已是最新，无法自测升级。
- M2 剩余代码工作量 = 0，可在 0.13.0 前完成。

（任务书里"M2 `make_manifest.py` 未建"已过期：脚本 277 行已存在，自带 `tools/release/tests/test_make_manifest.py` 9 例全绿。）
```

</details>

<details><summary>[1651] 2026-11-30 22:13:20 · USER</summary>

```text
附录 B 已加，正文七处同步改完。文件 `D:\Dev\StudyCheck\docs\h2_repair_queue_contract.md`，**56,400 B / 33,130 字符 / 767 行**，UTF-8 无 BOM，0 CRLF。6 个 JSON 块全部 `json.loads` 通过（示例组已改 `group_id` 并验证规则自洽）。

## 你问的三项

- **附录 B 篇幅**：6,025 字符 / 10,997 UTF-8 字节（占全文约 1/5）
- **字段总数**：**15（必填 14 + 可选 1）**。另 `confidence` 是可选注解字段，**不参与 15 的核算**，若把它算进去键总数是 16 —— 这个口径我在 §3 开头、§3.2、附录 B 裁决 3 三处都写明了，避免下一个人数出 16 来质疑
- **漏判冲突**：**发现 1 条真冲突 + 2 条不算冲突但会咬人的**

## 我补的一条真冲突（你表格里没提）

**`affected_students`：她写 ≥0，我原稿写 ≥1。**
不是笔误级别的差异——她的 `≥0` 意味着允许"仅自动巡检触发、无真实学生受影响"的条目入队，而我的 `≥1` 会把这类条目判为非法。我按"字段层以生产方为准"改为 **≥0**，并在 §3.1 #7 注明 `0` 的语义（排批次末尾但不排除其存在），附录 B 单列"B.4 补记｜一处我方原稿的口径错误"记这个账。**如果你的本意是"没人受影响就不该进队列"，那应该反过来压她改 ≥1，这条需要你一句话确认。**

## 两条不算冲突但会咬人的（已写进附录 B §B.6 运维提示）

1. **`sample_event_ids` 元素是 `dedup_key`，不一定是表主键。** 她原文如此，我照用并改了自己的措辞（原写"事件表主键"）。但若 K3/K6 要拿它回查 H2 事件表原始行，`dedup_key` 查不到主键，需要 H2 额外提供 `dedup_key → 行` 的映射，否则"抽样本复核"只能让黄恩琪人工代查。
2. **她的 11 字段只定义到"字段"，没定义载体。** 本契约在协议层补了 `schema`/`queue_kind`/`source`/`items[]` 包装。若她的实现习惯是导出表格，必须按 §8.3 用脚本转 —— 这条风险不小，因为她那份文档叫"清单格式定义"，很可能她脑子里是张表。

## 另外发现一个更深的问题（写进 §B.5 最后一行）

**她的中文三值模型装不下 K3 的真实状态。** `待修复`/`已修复`/`需人工` 里没有"已暂存未下发"这个态，而 `staged` 恰恰是 K3 的唯一产出态。这不只是"status 冗余"，是**模型缺一档**。所以裁决 1 删 `status` 不只是省字段——留着它，K3 就只有两个坏选择：把 `staged` 报成"已修复"（越权），或者什么都不报（信息丢失）。这句话我写在了 B.5 的表格下方，是给黄恩琪看的，不只给你。

## 四条裁决落点

- **裁决 1（删 status）**：§3.4 新增专门一条说明（冗余 + 越过职责边界两个理由）→ §6.1 加中文三值↔英文六值映射表 + "H2 不自行标记" → §B.4 裁决 1。映射表刻意标注 `已修复` ↔ `published` 是"严格区分"、`staged` 是"无中文对应，这是关键"。
- **裁决 2（group_id 去 reason_code）**：§5.1 加第 5 条硬约束（`VID-{assignment_id}-{bvid}-p{p}`）→ §3.1 #2 写进取值列 → §5.3 补一条"官方字段表本身也支持这个结论"（她要的'ID 恒定'和含 reason_code 自相矛盾）→ §B.4 裁决 2 完整论证（含"主因会随证据互换、ID 跟着漂移"这个她原规则自己破坏自己意图的点）。
- **裁决 3（11→15）**：§3 开头改口径、§3.1 标题改"必填字段（14 个）"、`reason_codes_extra` 从可选**升为第 14 个必填**、§3.2 只剩 `other_bvids`（可选）+ `confidence`（注解）→ §B.3 五个新增字段逐条写"没有它就会坏在哪"并标严重度（old_url 致命 / duration_seconds 高 / uploader 中 / reason_codes_extra 中 / other_bvids 低）。
- **裁决 4（+08:00、禁 Z）**：§2.1 `generated_at`、§3.1 #8/#9 写死 → **新增 §3.8「时间与时区」** 独立小节（含"静默换算会把时区差掩盖到有人发现首次出现早 8 小时才暴露"）→ §8.4 自检加一行 → §B.4 裁决 4 承认这是我方疏漏。

## §10 的处理（跟你说的不完全一样，说明一下）

§10 原来是"向后兼容"，没有"拍板项"节。我把标题改成 **「§10 向后兼容与裁决依据」**，新增 **§10.5 裁决依据（拍板项回溯）** 12 行表格：事项 / 结论 / 依据 / 落点。拍板 1 那一行依据列写的是「**已裁决**，依据见 H2 2026-11-23 定稿字段表与本契约附录 B 裁决 2」，措辞按你要求改了，不再出现"建议"。同一张表把拍板 2–7、裁决 1–4、加上 affected_students 那条全部收进，任何人翻到 §10 就能看到每条约束是从哪来的。

另外 §10.4 末尾补了一段要紧的：**11→15 的必填字段扩充不算破坏性变更**（依据：v1 截至今天无任何真实清单投产，K3 之前只能拿 `synthetic_wrong_part` 自造数据），并写死"**v1 首次投产之后**任何必填字段增删改一律走 v2，不得再以'还没跑顺'为由就地改"——否则 §10.1 的"新增必填升 v2"会被我们这次自己打脸。

## §11 仍是 7 条，没变

§11 前加了说明：裁决 4（时区）**不产生 K3 改码项**（K3 完全不解析这两个时间字段，仅透传），裁决 1（删 status）与裁决 2（改 group_id 规则）同样不产生改码项（K3 既不读 status 也不校验 group_id）。三条都是生产方侧变更，硬塞进 §11 会让黄君御去改不存在的代码。

## 其余同步

- §2.4 示例三条 `group_id` 改为 `VID-CS-NET-2026-A-BV1xx411c7mD-p5` 等，脚本已断言 `group_id == f"VID-{assignment_id}-{bvid}-p{p}"`
- §8.4 自检清单 12 行 → 15 行：加"无 status"、"group_id 规则不含 reason_code"、"14 个必填"、"时间以 +08:00 结尾无 Z"
- 顺手修了两处失效交叉引用（§3.3、§3.7 里写"按 §8.3 自检"，实际清单在 §8.4）
- 全文已无 "13 个"/"3 个可选" 残留（脚本 grep 确认 0 命中）

需要我把附录 B 单独抽一份给黄恩琪吗？她的部分涉及她改表结构（拆条目表/状态表）和改 group_id 生成规则，单独一份对接会比让她读整份契约高效。
```

</details>

<details><summary>[1655] 2026-11-30 22:13:31 · USER</summary>

```text
就是根据任务书的独立开发情况
```

</details>

<details><summary>[1657] 2026-11-30 22:14:03 · USER</summary>

```text
<conversation_history_summary>
<summary>

1. **Primary Request and Intent:**

   用户的请求按时间顺序：

   a. **归档今天的内容到知识库** — 把 2026-11-25 的会话内容（baseline sha 踩坑、按时率接口口径、服务器 DB 排查、论文交接包位置、黄恩琪 8 问状态）归档到本地 AI 知识库 `E:\UserData\Documents\ChatGPT\个人\AI知识库`。

   b. **判断任务分配** — 读取 5 份材料（PDF 项目任务书 + 4 人单独任务书），判断 2026-11-25 的任务重分配是否合理。

   c. **补充完善分配 + 生成自己的任务书** — 根据四人的任务书补成完整分配，另生成洪铭浩本人任务书。

   d. **用一份 MD 测试 0.12.1 版本** — 用《长春理工大学应用光学课程_P001-P004_逐视频作业》MD 实测 0.12.1 导入链路。

   e. **读取线上团队知识库** — 定位并读取桌面上的「团队知识库」桌面版（MCP 服务 + 本地镜像 `C:\Users\hong2\Desktop\团队知识库\workspace`）。

   f. **读取学习六份任务书** — 读取 `00_分工总表` + `01`–`05` 五份任务书，并按"可以开多 agent 一起跑"要求并行处理。

   g. **汇总今晚交接包** — 陆续收到四份交接包（黄君御 MDS、冯思语 UI质量、洪铭浩本人、廖一涵、黄恩琪），逐份核验并汇总。

   h. **批复廖一涵 5 个问题** — 隐私口径、机器标识、契约文档落点、523 测试是否达标、学生端"已修复"状态。

   i. **改口径：上报可以带学校姓名，机器标识也要带上** — 推翻此前"不带姓名学校"的结论。

   j. **汇总归纳各人完成情况，量化百分比** — 按六份任务书口径量化五人完成度。

   k. **不算合入，只算独立开发情况** — 去掉"进主干率"的扣分，重新计算。

   l. **就是根据任务书的独立开发情况** — 最终确认口径：纯粹按任务书定义的卡与人日，算独立开发完成度。

2. **Key Technical Concepts:**

   - **StudyCheck 项目**：Python + Django 后端（`02_后端/homework_web`）+ 前端（`03_前端`），位于 `D:\Dev\StudyCheck`，版本 0.12.1 → 0.13.0
   - **基线口径**：`v0.12.1` → `fe16ef1`（11-21 发布提交）；`baseline-0.12.1` / `baseline-20261122` → `b12cb5f`（11-23 `fix(thesis)`）；`3549b9fd` / `53b633e` 是冯思语/廖一涵本地提交，统一库不存在
   - **MD 两套形态**：课程册 `extract_archive_cards`（`L121/标题`，天生 0 评分块）vs 逐集 `extract_episode_cards`（`- P026 标题｜23:18｜url`，必带评分块）；`ARCHIVE_MIN_CARDS = 5` 阈值
   - **STUDYCHECK_EVAL_V1** 评分块 schema，存在三套不兼容变体（canonical / A 版 / B 版 `detailed_rubric.subpoints`）
   - **H2→K3→K6 数据链**：黄恩琪 H2 产出待修复清单 → 黄君御 K3 做候选替换 → K6 精确下发 + 状态回写
   - **K3 三元定位**：`assignment_id + 旧 bvid + 整数 p`，`stable_video_key` 由 `bvid + ?p=` 生成
   - **时效口径 D1–D5**：禁 1200 兜底、required 与 duration 拆两字段、分母用谱系片长不用 `required_seconds`
   - **发版门禁**：8 条（CI 全绿 ≥ 上版、清单三处一致、冒烟 11 步、升级数据完整、5 分钟看板可见、gitleaks 0、CHANGELOG+回滚、每卡 verify.md）
   - **迁移编号**：仓库最大 `0018_teacherfeedback_rubric_scores.py`，`0019` 空着
   - **多人 agent 并行**：用 `Agent` 工具（general-pu

> …（本条原文共 9566 字符，为 08:05 上下文压缩摘要，全文见 `docs/handover/20261201-conversation-full.md` 对应时间戳与 `-raw.jsonl`）…
```

</details>

<details><summary>[1658] 2026-11-30 22:14:03 · USER</summary>

```text
Please continue with the conversation based on the summarized context above. Maintain the same level of detail and helpfulness as before the summarization.
```

</details>

<details><summary>[1659] 2026-11-30 22:14:03 · USER</summary>

```text
合入预演完成，报告已写入 `D:\Dev\StudyCheck\文件库\板块交付\20261130_汇总\合入预演报告_20261130.md`。主干全程零改动，预演树在 `merge_dry\tree`（base 提交 69335f5，共 9 个提交）。

核心结论：

1) 廖一涵
- `0002`（app_logging）：可直接合，2 个新文件零冲突，import 全是标准库；实测 ast.parse OK + `import app_logging` 成功。
- `0001`（论文移植）：**不要合**。8 个文件全部已存在：guide_service.py / test_thesis_import_body_once.py / thesis_core.js 与主干**逐字相同**；thesis_service.py 主干多 11 行（docx 损坏转中文提示）；thesis.js 主干多 56 行（搜索/倒序/进度条）；thesis.css 主干是 0.12.1 主题变量版；web_desktop_app.py 与 index.html 报上下文失配，因为主干 712 行已有 `/api/thesis/` 路由、1243-1288 行已有 3 个 `_run_thesis_*_job`、24 行已有 nav。0001 是 6718a71 的旧版本，合它等于倒退。

2) 冯思语
- `0001`~`0006` 顺序打全部零冲突（0005 在裸基线上单独打会撞 urls.py，必须按序 + `git am --3way`）。
- `0007`：3 文件自动，只有 `CHANGELOG.md` 冲突——原因不是语义冲突，是两人都在表头插行，主干第 8 行已有 11-23 论文板块行。手工加一行即可。
- 增量 22 文件：20 自动，只有 `CHANGELOG.md` 和 `web_ui_probe/index.html` 手工。
- index.html 冲突根因在**主干自己的缺陷**：第 531 行把 `thesis.css` 的 link 粘在 `app.js` 那一行尾、丢了换行，导致冯的 hunk4 上下文对不上（hunk1/2/3 都能过）。建议顺手拆行。

3) 论文回退量化（快照 vs 主干 b12cb5f）
- `index.html`：thesis 61 → 0，净少 66 行（598→532），其中 -thesis 61 行、+thesis 0 行。
- `web_desktop_app.py`：thesis 30 → 0，净少 119 行（1868→1749），-thesis 30 行、+thesis 0 行。
- 合计 91 处引用归零，且会留下 thesis_service/guide_service/thesis*.js|css 五个孤儿文件（不报错、静默消失）。结论：这两个文件**只能走 diff/手工，禁止整文件覆盖**。走 diff 路径实测 61/30 一处没掉。

4) 校验原始输出
- 迁移：只有 1 个 `0019_student_deadlines.py`，依赖 0018，无重号。
- py 语法：44 个改动 .py 全过（ast.parse，未落 pyc）。
- js：4 个改动 js `node --check` 全过。
- 冲突标记：0。

5) 手工清单只有 2 个文件：`CHANGELOG.md`（两次表头插行）、`web_ui_probe/index.html`（拆 531 行 + 打 hunk1~3 + 手插 23 行对话框块）。`PROJECT_STATE.md`/`HANDOVER.md` 能自动合并，但 `PROJECT_STATE.md` 把两段声明插到了 H1 标题之前，文案里"未提交/保持 0.12.1"合入后与事实不符，需人工改写口径。

未解项：预演环境无 Django venv，没跑 manage.py test / pytest / migrate / 前端 e2e；语法全绿不等于业务全绿，合入后建议复跑冯自述的 113+53+26 与 `makemigrations --check --dry-run`。

建议合入顺序（含 --exclude 与手工步骤）在报告第 7 节，可直接照抄执行。
```

</details>

<details><summary>[1708] 2026-11-30 22:15:15 · USER</summary>

```text
@"D:\\微信\\xwechat_files\\wxid_goxd63pe66mv32_3c00\\msg\\file\\2026-11\\StudyCheck项目组_项目说明与改进任务书.pdf" 根据这个书来量化一下整体完成进度
```

</details>

<details><summary>[1764] 2026-11-30 22:19:54 · USER</summary>

```text
任务pdf是总体任务书，相关的任务分配以md个人分配为主
```

</details>

<details><summary>[1779] 2026-11-30 22:20:59 · USER</summary>

```text
洪铭浩 9 卡核验完成，报告已写到 `D:\Dev\StudyCheck\文件库\板块交付\20261130_汇总\_分人验收\01_洪铭浩.md`（37 条验收标准逐条判定，含 file:line 证据）。

【关键分支事实】main（ab906f3）**不含这 9 卡的任何交付文件**，M1–M9 全部产出在 `dev/muse-taskbook`。所有代码证据都取自该分支。

【各卡通过率】
- SC-01 令牌轮换 P0：**30.0%**（1P/1Pa/3F）— 轮换被 14:40 冻结令整体挡住；gitleaks 实测 54 条
- SC-02 清单自动生成 P0：**100%**（3P/1N-A）— portable_url 已修好，缺干净机热更新
- SC-03 建 CI P0：**25.0%**（2Pa/2F）— ci.yml 写了（4 作业）但零运行、无 remote
- SC-04 错误回传服务端 P0：**100%**（5P）— telemetry 18 项测试，全 5 条验收齐
- SC-05 设备令牌 P1：**50.0%**（1P/2Pa/1F）— 防冒名真做了；无设计文档、客户端无重新激活提示
- SC-06 生产安全配置 P1：**83.3%**（2P/1Pa）— 压测脚本已不存在，只留报告表格
- SC-07 0.12.1 收尾 P0：**33.3%**（1P/2F）— tag 有，CHANGELOG 无 0.12.1 条目
- SC-08 升级快照 P1：**12.5%**（1Pa/3F）— 整卡基本没开工（11-25 任务书里就没有对应 M 卡）
- SC-09 云端环境 P1：**12.5%**（1Pa/3F/1N-A）— 只有备份脚本+cloud.md，无 deploy.sh 回滚/无 webhook/未装

【合计】37 条：PASS 13、PARTIAL 8、FAIL 14、N/A 2，计入分母 35，**加权 48.6%**。P0 五张 57.5%，P1 四张 36.7%。

【三个最该补的验收条】
1. **SC-01 #2** gitleaks 全历史 0 条——`tmp/m1-gitleaks/report.json` 实测 54 条（53 generic-api-key + 1 curl-auth-header），既未整改也未进 .gitleaksignore；且 9 个历史包仍含**服务端现行** api_token，是唯一还在持续暴露的口子。直接卡死发版门禁 7。
2. **SC-03 #1+#2** CI 真跑一次——无 remote、Actions 零运行；且按其配置首跑必红：`04_测试与联调/tests` 有 2 项先天失败（RUNLOG_M3:73「2 failed, 994 passed」）。修不掉或移出 CI 范围，门禁 1 永远过不了。
3. **SC-07 #2** CHANGELOG 的 0.12.1 条目——tag 有、流水账无（最新发布条目仍是 2026-11-20 的 v0.12.0）。门禁 8 直接判死，且半天可补。

次席提请单列：**SC-08 #1 升级前 user_data 快照**，是 9 卡里唯一「功能整体不存在」的验收条（其余 FAIL 多是没装/没跑/没写文档），学生数据升级时裸露无保护。

口径提醒：SC-04/SC-02 的测试结果引交接包记录（18/18、6 passed），本次为只读核验未复跑（会建临时库）；SC-02 #1 的 portable_url 已做文件级复核，确为 `update_manifest.json:11` 非空。
```

</details>

<details><summary>[1790] 2026-11-30 22:21:40 · USER</summary>

```text
黄恩琪 5 卡核验完成，已写入 `D:\Dev\StudyCheck\文件库\板块交付\20261130_汇总\_分人验收\04_黄恩琪.md`（133 行）。

## 两条测试实跑结果（她自述属实）
环境：全局 python 3.13.14 **无 django**（`ModuleNotFoundError: No module named 'django'`），改用机器上已有的 `D:\Dev\StudyCheck\.venv-studycheck`（Django 5.2.17，与 requirements 一致），在交接包副本里跑：
```
$ python -m unittest receiver.test_timer_decision_sc33 -v
Ran 13 tests in 0.055s
OK
```
```
$ python manage.py test dashboard.tests_h3_error_report -v 2
Ran 17 tests in 0.559s
OK
System check identified no issues (0 silenced).
```
→ 「13 项 OK」「17 项 OK」都属实。SC-33 的 8 条序列每条都有手算 docstring + 写死的期望值断言 + 原因码断言，不是凑数。

## 五卡结果
| 卡 | 本期做 | 条数 | P/PARTIAL/FAIL/N/A | 通过率 |
|---|---|---|---|---|
| SC-31 指标定义表 | 做 | 7 | 5/1/0/1 | 91.7% |
| SC-33 有效时长判定 | 做 | 3 | 1/1/1/0 | 50.0% |
| SC-32 信任分 | 本期不做 | 3 | 0/0/3/0 | 0% |
| SC-34 错误看板 | 做 | 5 | 3/2/0/0 | 80.0% |
| SC-35 学习仪表盘 | 本期不做 | 4 | 0/0/4/0 | 0% |

两个合计口径：
- **含本期不做**：22 条，PASS 9 / PARTIAL 4 / FAIL 8 / N/A 1 → **52.4%**（11÷21）
- **剔除本期不做**：15 条，PASS 9 / PARTIAL 4 / FAIL 1 / N/A 1 → **78.6%**（11÷14）

## 三个必须写进汇总的硬点
1. **改动全部不在主干**。主干 `timer_store.py` 只有 398 行（交接包 889 行，多出 491 行 SC-33 段），`dashboard/error_analytics.py`、`error_report.py`、`error_dashboard.py`、`urls.py` 里的两条 error 路由、`ERROR_FIXTURE_PATH` 在主干**全不存在**。这批交付的真状态是「个人工作区能跑通，合进去还不能用」，要人工搬 10 个文件。
2. **SC-33 第 3 条（学生端今日有效时长与服务端误差 ≤5s）判 FAIL，她汇总里「误差 0 秒」不成立**：全库 grep「今日有效时长」0 命中；`03_前端/learning/timer_client.py:141` 只是把服务端下发的 `effective_seconds` 存进内存；`evaluate_effective_seconds` 只在测试里被调用，`receiver_server.py` 0 命中（她自己在交付说明 §7.5 也承认未接入）。所谓「对算 0 秒」是恒等式：客户端显示的是服务端原值，而服务端该值仍由旧规则（15s 空档、不判倍速/交互）产生。另：SC-33 一接入就会改口径（既有 `DEFAULT_HEARTBEAT_GAP_THRESHOLD=15.0` vs 要求 30 秒；服务端 `server_epoch` vs 心跳时间戳），必须先拍板。
3. **`docs/metrics.md` 不在源码树**：全库 `find -name metrics.md` 无结果，只有 `交付文档/docs/metrics.md`；主干 `docs/` 仅 3 个文件。卡片指定路径是 `docs/metrics.md`，下游 SC-34 把它当口径依据，得落进 `02_后端/docs/`。

## 其余判定要点
- SC-31：6 个指标全有专节，我抽核行号引用全对（`selectors.py:235 on_time_rate`、`:94-95` 两个阈值）。缺口是「正确率」只有壳（`metrics.md:93/97/98` 三处标「待拍板」，她自决「本期搁置」，原文要求「至少覆盖」）；第 7 条（冯思语用金标准逐个复算）无记录，按依赖他人计 **N/A**，若严格计 FAIL 则该卡降到 78.6%——这点我在文件里明写了，你可以按口径取。
- SC-33 第 2 条 PARTIAL：参数化 + 审计齐（`timer_store.py:858/886-889`，audit 含 actor/reason/from/to），但「后台」不存在——全库只有测试调用 `update_decision_params`，无 admin/命令/视图/页面。
- SC-34：「在 SC-04 数据之上」判 PARTIAL（她自述 `telemetry/` 与 `ClientEvent` 都不存在，实际读 234 条造数据 + `ErrorSource` 适配层）；「灰度期能回答新版是否高于旧版」判 PARTIAL（`compare_versions` 逻辑在、测试过，但无灰度真实数据，页面还要手工带 `?a=&b=`）。版本错误率分母 / Top10 双轴趋势 / 受影响学生数三条 PASS。
- SC-32/SC-35：零实现，逐条 FAIL；`00_分工总表:34` 与 `04_黄恩琪_任务书_v2:12` 都写了本期不做（SC-35 在总表 `:37` 是「未启动第 3–4 周增值项」）。

任务列表里 #7「核黄恩琪交付包并出合入结论」仍是 pending/无人认领——我只做了 5 卡验收这一半，合入结论那半没动，需要你派或告诉我接着做。
```

</details>

<details><summary>[1796] 2026-11-30 22:22:32 · USER</summary>

```text
口径修正已落到报告，`_分人验收\01_洪铭浩.md` 已更新（覆盖原文件）。两处 N/A 的处理如下：

**① SC-04（只算我负责的一半）**
- #1「同一异常上报 10 次，只显示 1 个指纹，计数为 10」→ **N/A**：`显示`属聚合视图/看板（黄恩琪 H2/H3）。证据里同时给出我方可交付的另一半：`telemetry/models.py` 的 `EventFingerprint`、`telemetry/fingerprint.py`、`telemetry/tests.py:120` 计数=10 的测试。
- #2「429/401/413」→ **PARTIAL**：限流 429（`views.py:145-154`，测试 `tests.py:130`）与 5MB→413（`views.py:216-220`，测试 `tests.py:188`）属我且已验；「未带令牌 401」落在接收接口（廖一涵 L3）边界，虽我实现了 `views.py:56`，但按分工不计为本人达成。
- #3 权限 403 → **PASS**（`views.py:259-261`，`tests.py:209` 教师403/管理员200/匿名401）
- #4 测试数 → **PASS**（18 个 test）
- #5 90 天 + purge_client_errors → **PASS**
→ SC-04 = **87.5%**（3P/1Pa/1N-A），无一 FAIL。

**② SC-08（不归我）**
- 整卡 4 条全 **N/A**，并在卡头写明「11-21 PDF 排在洪铭浩分区，但 11-25 MD 已划给冯思语」，证据栏只写归属，不再评 `version_manager.py`/`client_launcher.py`，原报告里对它的 FAIL/PARTIAL 判定已全部删除。
- 顺带一条交叉核对线索：我这边 11-25 任务书 M1–M9 总表 9 行里确实没有 SC-08 对应卡，`19.md:7-17` 也没有——说明全项目没人领过它，建议以 sc-fsy 的结论为准。

**修订后合计**
- 37 条：PASS **11**、PARTIAL **8**、FAIL **11**、N/A **7**，计入分母 30
- **加权 50.0%**（原 48.6%）
- P0 四张（SC-01/02/03/07，16 条）43.3%；若并入 SC-04 的五张口径为 52.6%
- P1 四张（SC-05/06/08/09，16 条）45.5%
- 各卡：SC-01 30% / SC-02 100% / SC-03 25% / SC-04 87.5% / SC-05 50% / SC-06 83.3% / SC-07 33.3% / SC-08 不适用 / SC-09 12.5%

**三个最该补的验收条**（未变，SC-08 移出后：）
1. SC-01 #2 gitleaks 全历史 0 条——`report.json` 实测 54 条（53 generic-api-key + 1 curl-auth-header），未整改未进基线；9 个历史包仍含服务端现行 api_token。卡门禁 7。
2. SC-03 #1+#2 CI 真跑一次——无 remote、Actions 零运行；按其配置首跑必红（04 套件 2 项先天失败，`RUNLOG_M3:73`）。卡门禁 1。
3. SC-07 #2 CHANGELOG 的 0.12.1 条目——tag 有、条目无（最新发布条目仍是 2026-11-20 v0.12.0）。卡门禁 8。
次席改为 **SC-09 #2 deploy.sh 备份→自检→回滚**（现脚本只有两处 `/health/` curl，无备份无回滚）。
```

</details>

<details><summary>[1799] 2026-11-30 22:24:54 · USER</summary>

```text
按新口径改完了，`_分人验收\04_黄恩琪.md` 已重写（195 行）：PDF 6 卡（含 SC-23）＋ MD 追加 H2/H3 单列一节，不混分母。

## 1) PDF 6 卡（26 条）
| 卡 | 本期做 | 条数 | P / PARTIAL / FAIL / N/A | 通过率 |
|---|---|---|---|---|
| SC-23 三处完成率口径统一 | 做 | 4 | 0/2/2/0 | 25.0% |
| SC-31 指标定义表 | 做 | 7 | 5/1/0/1 | 91.7% |
| SC-33 有效时长判定 | 做 | 3 | 1/1/1/0 | 50.0% |
| SC-32 信任分 | 本期不做 | 3 | 0/0/3/0 | 0% |
| SC-34 错误看板 | 做 | 5 | 3/2/0/0 | 80.0% |
| SC-35 学习仪表盘 | 本期不做 | 4 | 0/0/4/0 | 0% |

- **含本期不做：12 ÷ 25 = 48.0%**（26 条，PASS 9 / PARTIAL 6 / FAIL 10 / N/A 1）
- **剔除本期不做：12 ÷ 18 = 66.7%**（19 条，PASS 9 / PARTIAL 6 / FAIL 3 / N/A 1）

## 2) MD 追加项 H2＋H3（5 条，不进分母）
| 项 | 条数 | P/PA/F/N | 通过率 |
|---|---|---|---|
| H2 回传数据整理与归纳 | 3 | 2/0/1/0 | 66.7% |
| H3 后台自动跑错误＋自动报告 | 2 | 2/0/0/0 | 100% |
| 合计 | 5 | 4/0/1/0 | **80.0%** |

计数边界（已写进文件）：H2 计「两个聚合／待修复清单导出／造数据」，共用底座 `error_analytics.py` 只在 H2 计一次；SC-34 只计展示层（页面/按版本错误率/Top10/受影响学生数/灰度门禁），不重复计聚合；H3 只计命令＋样例报告。

## 3) 三条自述测试的实跑原始输出（全部实测，非引用）
```
$ python manage.py test dashboard.tests_h1_completion_rate        # SC-23，新跑
Found 32 test(s). / Ran 32 tests in 2.352s / OK

$ python -m unittest receiver.test_timer_decision_sc33            # SC-33
Ran 13 tests in 0.055s / OK

$ python manage.py test dashboard.tests_h3_error_report           # SC-34
Ran 17 tests in 0.559s / OK
System check identified no issues (0 silenced).
```
外加 H3 命令冒烟：`manage.py error_report --days 7 --as-of 2026-12-01T00:00:00+08:00` 退出码 0，输出 53 行，与仓库内 `docs/error_report_sample.md` **diff 仅「生成时间」一行不同** → 样例报告可复现。全局 python 无 django，全部用 `.venv-studycheck`（Django 5.2.17）。

## SC-23 具体判定（这张是新增的重点，结论比预期低）
- **唯一实现成立**：`selectors.py:36` 全库唯一 `completion_rate()`，`completion` 别名在 `:58`；32 项金标准测试过。
- **第 1 条「三处数值一致」→ PARTIAL**：测试确实断言了「看板 `build_analytics` = 报表 `build_reports` = 导出 xlsx = 日矩阵」同值（`tests_h1_completion_rate.py:283-345`），但原文点名的 `progress.py`、`roster_progress.py` **全库没有 `completion_rate` 调用**（0 命中），字面「三处」不存在，被替换成「两页＋导出一致」。
- **第 2 条「测试进入 CI」→ PARTIAL**：`ci.yml:59` 会跑 `manage.py test dashboard`（能带到该文件），但 ① 测试文件在 main / dev/muse-taskbook 均 `path does not exist`；② `ci.yml:11` 自述 GitHub Actions 从未真实跑过。
- **第 3 条「名单查询统一用 selectors 的函数」→ FAIL**：`selectors.py:275 active_students()` 自称唯一，但 `analytics.py:94-97` 与 `reports.py:152-158` 各私有重写了一遍 `role=STUDENT, user__is_active=True` 过滤，`active_students()` 实际只有 `audience.py:117`、`selectors.py:536`、`wizard.py:234` 在用。（过滤条件字面相同，暂无口径分叉风险，但硬要求没达成。）
- **第 4 条「审计人核对 16 处调用点」→ FAIL**：实测非测试调用点 **7 处外部**（`analytics.py:199/241/267/290`、`reports.py:306/452/474`）＋2 处模块内（`selectors.py:248`、`:507`）=9 处，凑不到 16；交接包 5 份文档 grep「16 处／调用点」0 命中，无审计签字。她自己的任务书也只写「analytics 四处、reports 三处」。

## 补一条比上次更硬的全局发现
**她所有产出不在任何 git 分支**：仓库无 `dev/huangenqi-analytics` 分支；`git show main:.../selectors.py` 与 `dev/muse-taskbook:` 里都没有 `completion_rate`（main 只有 1 处，是日矩阵的 dict key），`tests_h1_completion_rate.py` 两分支都不存在；当前检出分支 `dev/muse-fix-duration-20261129` 的 `selectors.py` 320 行、`:274` 仍是 `100.0*cells/total if total else None` 的旧写法。所以 SC-23 的「收口」目前只在她工作副本里成立。

另：H2 的**待修复清单导出确实没做**——`修复清单/repair/fix_list` 在 `02_后端` 全库 0 命中，只有需求原文 `docs/H2_待修复清单_11字段原文.md`（11 字段），有契约无实现；这是 K3 的输入，建议在汇总里点出来。造数据实测 234 条、聚合出视频 4 组＋软件 6 组＝10 组，正好卡在 MD 的「≤10 个问题组」验收线上。
```

</details>

<details><summary>[1802] 2026-11-30 22:25:06 · USER</summary>

```text
黄恩琪交付包核验完成。报告已写入：
D:\Dev\StudyCheck\文件库\板块交付\20261130_汇总\黄恩琪交付核验_20261130.md

【一句话结论】不能整包/整目录覆盖合入。她这份"完整源码副本"是 b12cb5f 时代旧快照；能合，但只能挑文件在主干上重做。

【最关键、你可能没预期的一点】
主库 HEAD 不是 b12cb5f，而是 ddbcbe2，b12cb5f 只是它的祖先——HEAD 领先 22 个提交、+5275 行/55 文件。所以"对 b12cb5f 比对"这件事本身就会误导；真正合入目标是 ddbcbe2。

【1 真实改动集】
• 对 b12cb5f：她多 15 / 缺 74 / 改 15（差异合计 104，不是她说的 14 个）
• 对 HEAD ddbcbe2：她多 14 / 缺 103 / 改 41
• 她严重漏报：除她说的 12 个外，实际还改了 analytics.py/reports.py/selectors.py、两个 teacher_*.html、receiver_server.py（H1 完成率 + W-05 复核策略）
• 真正新增且 HEAD 没有的只有 14 个（SC-33 测试、H3 全套、review_policy、H1/W-05 测试、fixtures），其中 homework.db 是本地库应剔除

【2 完整性：既不完整也不自洽】
• 对基线缺 74：整个论文板块（thesis_service.py、web_ui_probe/thesis.*、测试、文档）
• 对 HEAD 缺 103：telemetry 应用整包（SC-04b）、device_auth（SC-05）、insights 测试等
• 决定性证据：她包里【有】on_time_readonly.py，却【没有】同一提交 c155e7d 在 urls.py 里加的 insights 路由 → 这份副本不是任何连贯 git 状态，是手工拼的混合体，不可当 merge artifact 信任

【3 测试复跑：与声称完全相符】
• SC-33：Ran 13 tests … OK（✅ 13）
• H3：Ran 17 tests … OK（✅ 17）
（系统 python 无 Django，用 .venv-studycheck 跑的）

【4 SC-33 缺口：是"设计未定"不是偷懒】
evaluate_effective_seconds 全包无调用点。落库在 apply_heartbeat（逐跳累加、15s 阈值、服务端时间）。缺的是四件事不是一行：①客户端缺 交互/倍速/作答输入/seek/window 字段（要改协议+迁移）②逐跳累加 vs 批量覆盖语义冲突 ③时间基准15s vs 30s 口径待拍板 ④config 路径未定。最小接入 30–40 行，完整接入 100–150 行+1 migration。她按"冲突先停下"处理，是对的。

【5 H3 能跑，但与主干 telemetry 重复造轮子】
• error_report 实跑退出码 0，生成的报告与她 sample.md 逐行一致（仅生成时间不同），可复现满分
• 但主干 f361d83 已交付 telemetry/（ClientEvent 模型 + fingerprint.py）。她 H3 说明书说"telemetry 不存在"已过时；她的 normalize_fingerprint 是第二套指纹算法 → 合入后两套口径，报告/看板与 telemetry 聚合表会对不上。必须改造后再合

【6 三文件冲突预判：全部是旧版，全会回退已入库功能】
• urls.py：她无 api/assignments/insights/ → 覆盖即删冯思语 M4 只读按时率接口。位置不同、三路合并可自动合，但禁止整文件覆盖
• settings.py：她无 telemetry app → 覆盖即让 SC-04b 失效。手工补 ERROR_FIXTURE_PATH 一行即可
• receiver_server.py：她无 device_auth → 覆盖即删 SC-05 设备鉴权（安全回退）。手工补 review_policy 调用
三文件都必须"在 HEAD 版上手工重做"，不能取她副本

【8 合入顺序建议】
①先落纯新增文件（SC-33 纯函数末尾追加、H3 全套、review_policy、H1/W-05、fixtures）——timer_store 是纯追加不冲突，analytics/reports/selectors 主干自基线未改可干净套用
②三文件手工重做（保留 insights/telemetry/device_auth）
③剔除 homework.db 和两个旧前端文件
④H3 改为读 telemetry.ClientEvent、复用 telemetry/fingerprint.py
⑤SC-33 接入另开任务，等口径拍板

【要她补的】
• 下次交付给 git format-patch / git diff，不要再给整目录快照
• 说明为何有 on_time_readonly.py 无 insights 路由
• 基线四个 commit 号不一致是团队级问题，需先统一"合并目标=HEAD ddbcbe2"
```

</details>

<details><summary>[1817] 2026-11-30 22:25:56 · USER</summary>

```text
三块内容在文件里已经有了——你收到的是我 v1 的回报，文件本身在上一轮就已按新口径整体重写成 v2（不是 5 卡版），这轮我又补了两处：① 开头标明「v2，v1 已被整体覆盖」；② SC-23 下面加了一块「三项直查」逐条给结论。不用再重写，`04_黄恩琪.md` 现 201 行，六个卡＋H2/H3 全在。

## 三个数
- **SC-23 通过率 25.0%**（4 条：PASS 0 / PARTIAL 2 / FAIL 2）
- **H2 通过率 66.7%**（3 条：PASS 2 / FAIL 1）
- **H3 通过率 100%**（2 条：PASS 2）

## PDF 6 卡新分母新比例
- **含本期不做：26 条，12 ÷ 25 = 48.0%**（PASS 9 / PARTIAL 6 / FAIL 10 / N/A 1）
- **剔除本期不做：19 条，12 ÷ 18 = 66.7%**（PASS 9 / PARTIAL 6 / FAIL 3 / N/A 1）
分卡：SC-23 25.0%｜SC-31 91.7%｜SC-33 50.0%｜SC-32 0.0%｜SC-34 80.0%｜SC-35 0.0%

## SC-23 三项直查（你要的三个核验点）
1. **只有一个 `completion_rate()`** — `grep -rn "def completion_rate" --include=*.py` 全库 1 处实现（`selectors.py:36`）；另一条命中是 `:61 def completion_rate_text`（只做文案，不是第二份算法），别名 `completion = completion_rate` 在 `:58`。**没有第二份实现。**
2. **三处调用不全走它** — 分析页 `analytics.py:199/241/267/290`、报表 `reports.py:306/452/474`、导出走 `_sheet_rows()` 复用报表结果，这三类都走；但 `progress.py`、`roster_progress.py` **根本没有完成率计算**（0 命中），原文点名的「三处」在现码只剩「看板＋报表＋导出」。
3. **有金标准测试且实跑通过** — `dashboard/tests_h1_completion_rate.py` 32 项，`Ran 32 tests in 2.352s / OK`。

SC-23 四条的判法（对应 PDF 原文「三处数值一致，测试进入 CI；名单查询统一使用 selectors 里的函数，审计人核对 16 处调用点」）：
- 三处数值一致 → **PARTIAL**：测试真的断言了「看板＝报表＝导出＝日矩阵」同值（`:283-345`），但 progress/roster 两个文件没这个指标，字面三处无法断言。
- 测试进入 CI → **PARTIAL**：`ci.yml:59` 跑 `manage.py test dashboard` 能带到，但该测试文件在 main / dev/muse-taskbook 都 `path does not exist`，且 `ci.yml:11` 自述 GitHub Actions 从未真实跑过。
- 名单查询统一 → **FAIL**：`selectors.py:275 active_students()` 自称唯一，但 `analytics.py:94-97`、`reports.py:152-158` 各私有重写了一遍 `role=STUDENT, user__is_active=True`（过滤条件字面相同，暂无口径分叉，但硬要求没达成）。
- 16 处调用点审计 → **FAIL**：实测外部调用 7 处＋模块内 2 处＝9 处，凑不到 16；无任何审计签字。

## H2 三个确定结论
- **条数：234 条**（`json.load` 实测 `events len=234`，不是 200；版本分布 0.11.9/0.12.0/0.12.1 = 80/120/150）；含噪声：1 条 dup `dedup_key`、1 条非法原因码、1 条无堆栈（→需人工 2 条）。
- **两个聚合视图**：`error_analytics.py:310 _video_top`（视频问题，按 `assignment_id+bvid+p+reason_code` 拆条）＋`:337 _software_top`（软件问题，按 `(exc_type, fingerprint)` 聚合）。实跑聚合 **视频 4 组＋软件 6 组＝10 组**，正好卡 MD 的「≤10 个问题组」。判 PASS（注：落在 `error_analytics.py` 而非任务书写的 `telemetry_analysis.py`，「视图」以聚合函数存在、由 SC-34 页面渲染）。
- **待修复清单导出：确认不存在**。`修复清单 / repair / fix_list / to_fix` 在 `02_后端` 全库 **0 命中**；只有需求原文 `交付文档/docs/H2_待修复清单_11字段原文.md`（11 字段），**有契约无实现**。判 FAIL。

## H3（与 SC-34 不重复计数的切法）
- `error_report.py` 管理命令 + 样例报告 → **算 H3**（命令实跑退出码 0、53 行；样例报告与实跑输出 diff 仅「生成时间」一行 → 可复现）→ 2/2 PASS。
- 看板页面/路由/模板/三段展示 → **算 SC-34**；共用底座 `error_analytics.py` 只在 H2 计一次，SC-34 不重复计聚合。

两件事：任务 #7 合入结论我不动了；SC-31 第 7 条的「若严格计 FAIL，本卡降为 78.6%」那句保留在第 102 行，没删。
```

</details>

<details><summary>[1820] 2026-11-30 22:32:46 · USER</summary>

```text
已完成，写入 `D:\Dev\StudyCheck\文件库\板块交付\20261130_汇总\_分人验收\03_冯思语.md`（189 行，只读，未改任何文件）。

## 五卡通过率
| 卡 | 条数 | P/PARTIAL/FAIL/N-A | 标准 | 严格 |
|---|---|---|---|---|
| SC-21 门禁+冒烟清单 | 3 | 1/0/0/2 | 100.0% | 33.3% |
| SC-22 干净机矩阵 | 4 | 1/1/1/1 | 50.0% | 37.5% |
| SC-23 三处完成率口径 | 4 | 0/2/2/0 | 25.0% | 25.0% |
| SC-24 错误/反馈/难度界面 | 5 | 2/1/1/1 | 62.5% | 50.0% |
| SC-25 值班制度 | 4 | 1/0/0/3 | 100.0% | 25.0% |
| 合计 | 20 | 5/4/4/7 | 7/13=53.8% | 7/20=35.0% |

标准口径=N/A 不计入分母；严格口径=N/A 视为未达成。**两个数都不能读成"通过"**，真实状态是"提交待他验"。

## 三条最关键缺失
1. **"由他人独立执行"这一类验收一张都没发生过**——SC-21 的独立冒烟（`smoke_checklist.md:35` 签字栏全"待填"）、SC-24 的两名学生试用（`student_usability.md:9-10` 全"未验证"）、SC-25 的连续两周值班（`oncall.md:49` 自判"阻塞"）共占 6 条 N/A。结构上必须由别人/由时间完成，但也正因如此 5 张卡没有一张今天能签发版。
2. **SC-22 是"工具验收"不是"矩阵验收"**：66 格全 `blocked`、零台机器跑过、66 格 `feedback_id` 全空、`candidate` 五字段全空。工具侧我双向实测过（不完整报告 exit 1 列 130+ 条 BLOCK；内存合成完整报告 `ISSUES= []` 无误拦），但把"quality_gate 能拦"写成"矩阵已测"会让发版否决权失效。
3. **SC-23 作为复核方交付为空**：`progress.py`/`roster_progress.py` 在她 69 文件快照里根本不存在（真源里各有独立算法 `progress.py:327/1003`、`roster_progress.py:65-70`），口径定稿自己写了"不改动 progress.py"（`:28`）；"审计 16 处调用点"实测外部只有 7 处、无审计记录无签名；"名单统一走 selectors"被 `analytics.py:95`、`reports.py:152-157` 两处私有重写破坏。她既没确认一致、也没把不一致签出来。判定与 `04_黄恩琪.md` 的 25% 保持一致。

## 三个你可能要用的新事实
- **SC-21/22/25 的交付物和 `quality_gate.py` 在真源 v0714 里全部不存在**：真源根无 `docs/`、`04_测试与联调/` 无 `quality/`，全盘搜 `release_gate.md`/`smoke_checklist.md`/`oncall*.md`/`quality_gate.py` 0 命中。只存在于 22 个未提交增量文件里。所以"交付物存在且可用"=是，"已进主干"=否。
- **快照基线混装**：前端 `index.html` 60565B 无 thesis（真源 64217B 有 61 处），后端 `selectors.py` 却有 `completion_rate()`（真源没有）。前后端不同基线，不能当整版覆盖主干。**SC-24 的 PASS 只在她的分支内成立**；整文件覆盖会整块回退论文板块（与你 task#4 的结论一致）。
- 69/69 sha256 我独立复核通过（CRLF 需 `tr -d '\r'`）；`ui_id_check.py` 我用真源工具对着她快照 `index.html` 实跑：277 id、缺失 0、`PASS（问题数 0）`；`quality_gate.py check` 对阻塞 json 实跑 exit 1。

补充边界：本机无 pytest，`test_quality_gate.py` 我没独立跑，改引她 47 项证据（`47 passed in 21.87s`，命令含该文件）+ 用 `evaluate()` 双向实测替代；SC-23 的 32 项金标准实跑引 `04_黄恩琪.md:11-17` 原始输出，非我复跑；未跑 588 项全量后端套件。
```

</details>

<details><summary>[1826] 2026-11-30 22:33:47 · USER</summary>

```text
黄君御 5 卡验收完成，报告已写：D:\Dev\StudyCheck\文件库\板块交付\20261130_汇总\_分人验收\05_黄君御.md（只读核验，未改任何文件、未 git 提交）

## 五卡通过率（26 条验收，0 PASS / 4 PARTIAL / 19 FAIL / 3 N/A）

| 卡 | 本期 | 条数 | P/PARTIAL/F/N | 通过率 |
|---|---|---|---|---|
| SC-41 MD校验进CI＋B站分P核对 | 做 | 7 | 0/4/3/0 | **28.6%** |
| SC-42 MD Skill并入主干 | 做 | 4 | 0/0/4/0 | **0%** |
| SC-43 难度分档A/B/C | 本期不做 | 4 | 0/0/4/0 | **0%** |
| SC-44 视频可播放率 | 本期不做(仅留埋点) | 5 | 0/0/3/2 | **0%** |
| SC-45 依赖锁定＋新机一条命令 | 做 | 6 | 0/0/5/1 | **0%** |

**两个合计口径**
- 含本期不做：26 条，分母 23（N/A 3），通过率 **8.7%**（2.0/23）
- 剔除本期不做（去 SC-43 4条＋SC-44 5条）：17 条，分母 16（N/A 1），通过率 **12.5%**（2.0/16）
- 两种口径分子都只有 SC-41 的 4 个 PARTIAL，**没有一条 PASS**。该做的 17 条里 12 条 FAIL。

## 三条硬结论
1. **5 张卡的交付物一件都不在主干。** 主干无 `skills/`、无 `requirements-lock.txt`、无 `scripts/bootstrap.ps1`、无 `03_前端/learning/md_builder.py`、根目录无 README。他的交付线是 K1–K6 独立包，任务书里自己写的就是「主项目待接入」。
2. **SC-41 是「能力有、接入零」。** `--verify-remote`/±2s/24h 缓存/出稿拦截在独立包里真实存在且有单测；主干同名 `check_episode_md.py` 340 行无这些参数（全仓 grep verify-remote 命中 0）。CI 的 `md-check`（.github/workflows/ci.yml:105-123）是**双重空转**：找不到 skill → exit 0，找到了也「暂不执行」→ exit 0，从不跑体检；无 paths 过滤。教师后台「可下发」（dashboard/md_library.py:235-249）只看本地 `validation.ok`，不看远端。
3. **SC-42 两份 Skill 都没进主干**（都在 打包交付区，8 文件 md5 完全一致，目前不存在不一致），且 SKILL.md:31 要求「rubric 合计 10 分」与项目 100 分口径冲突。「用 Skill 生成 10 集 MD」全库无任何产物/记录。SC-45 四个步骤件一件没做，`03_前端/README.md` 乱码仍在（19 处），硬编码 D:\Dev 残留 7 文件。

## 62 项测试复现不了（重要，能证伪他的自述）
- 他的包 `mds_1130/…/md_studio`（无 vendor）：`Ran 19 tests`，`FAILED (errors=9)`，8 个 `No module named 'learning'`
- 他的 `_verify_mds`（**带 vendor**）：`Ran 61 tests`，`FAILED (failures=1, errors=9)`，缺 `linkaudit`、`tools.compare_k1_reference`，另有 1 项真失败（test_date_is_not_detected_as_learning_day）
- 同一份源码三天三个数：K1 报告 31 项 / K2 报告 56 项 / 汇总 62 项
- 他 K1 报告 :104-107 自己写了包缺 4 个 md 和 storage 目录会 error —— 他知道包不完整，仍把 62 项写进交付结论

## K1 39 集（单独项，不占五卡分母）
- **39 卡/117 题/0 ERROR/0 WARN：全量 0 达成。** K1报告:141「只验证了 P001 单集」、:142「这是全量目标，单集只证明链路通」；全库找不到任何 39 集候选 MD；handoff:12 明说旧成品「不得作为通过验收的证明」。仅 P001 单集 0 ERROR 0 WARN、100 分有据（且 100 分是他修掉 `build_project` 未写 total_points 的真 bug 之后才通的，这点算真实贡献）。
- **人工审题：0 交付。** K1报告:143「无独立人工参考稿，逐字比对做不了…将由我逐题自审并标注不确定项」（将来时）；handoff:13/29/36 三处口径一致「逐题人工比对和人工确认尚未完成」「也没有本轮成功的 39 集新 MD」。

## 两个需你定的口径
1. SC-41 第 6 条（附录 A.5「39集指向31P」报 11 张不匹配）我给了 PARTIAL：11 张能检出，但样本是他自己复制 K1 工程改最后 11 卡造的（k2_acceptance.json 里 `synthetic_bad`，文件名就叫「K1_模拟11张卡错链.md」），**原件实测只 2 张错配**（P008/P035）。按原文严格口径应为 FAIL，我在报告里写明了这个分歧点，你要更保守可以直接改 FAIL（SC-41 会降到 21.4%，五卡 7.7%/11.1%）。
2. SC-45 我把验收那句拆成两行：前半「30分钟按README启动」判 FAIL（根目录无 README、03_前端 README 乱码、无 bootstrap/lock，物理走不通，失败原因是他自己的交付物没交，不算"依赖他人"）；后半「测试数与 CI 一致」判 N/A（CI 从未运行，无基准）。如果你认为整句应合成一条，SC-45 分母变 5、五卡总条数 25，通过率不变（仍 0 PASS）。
```

</details>

<details><summary>[1863] 2026-11-30 22:38:40 · USER</summary>

```text
@"D:\\微信\\xwechat_files\\wxid_goxd63pe66mv32_3c00\\msg\\file\\2026-11\\廖一涵_今晚汇总包_20261130.zip" 补充
```

</details>

<details><summary>[1878] 2026-11-30 22:39:01 · USER</summary>

```text
线上知识库也有上东西
```

</details>

<details><summary>[1894] 2026-11-30 22:39:24 · USER</summary>

```text
完成一半先收尾吧，我要转场了
```

</details>

<details><summary>[1901] 2026-11-30 22:39:44 · USER</summary>

```text
廖一涵 5 卡核验完成，报告已写入
D:\Dev\StudyCheck\文件库\板块交付\20261130_汇总\_分人验收\02_廖一涵.md
（文件库被 .gitignore 忽略，仓库零改动；未 checkout/apply/am；只跑了一个论文回归文件 + 读只读工具）

【五卡通过率】
- SC-11 论文板块合入主干（P1）：60.0%（1 PASS / 4 PARTIAL / 0 FAIL）。口径按你的要求：主干有完整可用论文板块（6718a71），且是他 0001 补丁的超集，功能层面已达成；扣分全在证据——无 PR、无合入前后测试原始输出、零截图（交接包 03_测试证据/截图/ 只有占位 说明.txt）、论文板块本身没有「提交→回执」环节。
- SC-12 统一日志与崩溃捕获（P0）：70.0%（3 PASS / 1 PARTIAL / 1 FAIL）。
- SC-13 一键反馈与日志包回传（P0）：12.5%（0 PASS / 1 PARTIAL / 3 FAIL）。
- SC-14 学习记录器（P2，本期不做）：0.0%（5 FAIL）。
- SC-15 开发者版与通道（P1，本期不做，11-25 已划给洪铭浩）：0.0%（4 FAIL）。

【两个合计口径】
- 含本期不做：23 条，PASS 4 / PARTIAL 6 / FAIL 13 / N/A 0 → (4+3)÷23 = 30.4%
- 剔除本期不做（SC-14+15 共 9 条）：14 条，PASS 4 / PARTIAL 6 / FAIL 4 → (4+3)÷14 = 50.0%
- 附带第三口径：只看本期真正要他做且客户端归他的 SC-12+SC-13 = 9 条 → 38.9%

【三条最关键缺失】
1) SC-12 只是"库"不是"功能"：全库 grep app_logging 只命中它自己和测试，desktop_app.py / web_desktop_app.py 启动处零调用；web_ui_probe/app.js 无 window.onerror / unhandledrejection 转发（补丁只有 2 个新增文件）；app_logging.py 不在主干，2692283 在统一库不存在。所以"三源都要进 app.log"这条实质未达成（我手动调钩子能证主线程+后台线程带完整堆栈，但不是客户端里会发生）。11-25 任务书标"已完成（2692283）"建议改口径为"已交补丁、待合入+待接入启动"。
2) SC-13 客户端 0 行：L3 上报/发件箱/反馈包/同意开关全无，03_前端 全目录 grep api/telemetry = 0。服务端已就绪（洪铭浩 f361d83 M5：批量≤50、dedup、限流、FB 编号、admin 按 package_id 搜、下载权限，18 例测试）但客户端不产生包，端到端断掉，且 M5 标"待上线"。这条卡着黄恩琪 H2、黄君御 K3/K6。我按 PARTIAL 只给了"研发后台能按编号找包"一条，并明确不计为廖的产出。
3) SC-11 证据链全空但功能在：主干 index.html thesis 61 处 / web_desktop_app.py 30 处齐全，我实跑 tests/test_thesis_import_body_once.py 10/10 通过；但回滚说明只在 文件库/板块交付/20261121_.../论文板块_新增说明与回滚.md（且已过期：写"删 4 文件 3 段"，漏 _run_thesis_guide_job），没进 PR；界面 ID 工具 --allow-new 才 PASS（默认严格模式 82 条全为"新增 id"），且工具 JS_FILES 不含 thesis.js（我另行核对 50 个 id 全在）。

【顺手实测到的两个补充事实（可写进汇总）】
- app_logging 34MB 实写 → 6 个文件（log + .1~.5，25.25MB），5MB×5 轮转配置真的对，所以 SC-12#2 判 PASS。
- 他 0002 补丁合入预演报告判"可直接合、零冲突"这条我复核一致；但合了也只是"库到位"，还需 2 行启动接入 + app.js 一段才算 L1 上线。

另：报告中已标注 SC-15 与洪铭浩那份不重复计功（01_洪铭浩.md 只评了 SC-01~09，SC-15 未被评分，不冲突）。
```

</details>

<details><summary>[1908] 2026-11-30 22:40:08 · USER</summary>

```text
口径修正已补完，追加在 `03_冯思语.md` 末尾「附录（口径修正后追加）」（A/B/C/D/E 五节，前文 5 卡章节未动，总行数 294）。**两个数字分开给：**

## PDF 5 卡（SC-08/21/22/24/25，SC-23 已摘出）
| 卡 | 条数 | P/PARTIAL/FAIL/N-A | 标准 | 严格 |
|---|---|---|---|---|
| SC-08 升级前快照与失败回退 | 4 | 0/1/3/0 | 12.5% | 12.5% |
| SC-21 门禁+冒烟 | 3 | 1/0/0/2 | 100.0% | 33.3% |
| SC-22 干净机矩阵 | 4 | 1/1/1/1 | 50.0% | 37.5% |
| SC-24 错误/反馈/难度界面 | 5 | 2/1/1/1 | 62.5% | 50.0% |
| SC-25 值班制度 | 4 | 1/0/0/3 | 100.0% | 25.0% |
| **合计** | **20** | **5/3/5/7** | **50.0%（6.5/13）** | **32.5%（6.5/20）** |

## MD 3 追加项（不进 PDF 分母）
| 项 | 条数 | P/PARTIAL/FAIL/N-A | 标准 |
|---|---|---|---|
| C-1 教师个人截止 | 4 | 2/1/0/1 | 83.3% |
| C-2 视频高清下载 | 4 | 2/1/0/1 | 83.3% |
| C-3 狗狗智能分析 | 4 | 1/1/1/1 | 50.0% |
| **合计** | **12** | **5/3/1/3** | **72.2%（6.5/9）／严格 54.2%** |

## SC-08 关键结论：回退真做了、快照完全没做
- **回退侧 PARTIAL**：`MAX_START_FAILURES=2`(:41)、`rollback()`(:373)、`record_start_result`(:420-424)、`client_launcher.py:72-82` 记失败、`:35-69` Popen 交接回滚。我实跑 `pytest 04_测试与联调/tests/test_hotupdate_version_manager.py` → **36 passed in 1.83s**（含 `:174` 两次失败自动回滚、`:311` 回滚后交接旧版）。不给 PASS：①「上报错误事件」依赖廖一涵 L3；② 单测造的是 `"fake"` 文本 exe，从没打包真崩溃版本；③ `_handoff_if_needed` 仅 `sys.frozen` 生效（`client_launcher.py:13`）。
- **快照侧 3 条硬 FAIL**：`version_manager.py` 704 行里 `zip/make_archive/backups/USER_DATA_DIR/disk_usage` 全无；`shutil` 只在 `:281-284` copytree 装版本、`:365` rmtree 清 .bad；`USER_DATA_DIRNAME`(:48) 只在 `:164` 拼布局路径。设置页无「恢复到某次升级前的数据」，无空间检查。

## 两条请你裁的口径
1. **SC-24 第 5 条（难度档位）可能被 MD 减分**：PDF 要「档位选择+档位说明」我判 FAIL；但 MD `:66` 写「SC-43 本期不做，只留位置」。若按 MD 改 N/A → SC-24 变 83.3%，PDF 5 卡升到 **54.2%（6.5/12）**。我按你「其余不变、按 PDF」保留 FAIL，替代值已写进附录 E。
2. **SC-08 与 sc-hmh 结论会打架**：他整卡记 N/A（理由是「本轮没人领」），我判 4 条 12.5%（依据是「代码事实」）。请求汇总只取我这份；已发消息同步他，让他 19.md 保持 N/A 不动，需要补一行时引用「回退已实现＋36 项测试通过／user_data 快照未实现」。

## 两处证据升级（不影响原判定）
- 找到 `D:/Dev/StudyCheck/.venv-studycheck/Scripts/python.exe`（含 pytest+Django 5.2.17），`test_quality_gate.py` 我**亲自跑通 18 passed in 0.34s**（须加 `--basetemp=/tmp/qg_temp`，否则默认 basetemp 的 `pytest-current` 在沙箱 unlink 报 WinError 5）。所以前文「本机无 pytest」那条已过时，SC-22 的工具证据现在是我实跑而非引用她 47 项。
- MD 三个追加项的真源对照：`StudentDeadline`/迁移 0019、`bv*+ba/b`（无 720 上限）都**只在她分支**——真源 migrations 最大仍 `0018`、`video_service.py:2230` 仍是 `height<=720`。这三项"已交付"全部是分支内交付。
```

</details>

<details><summary>[1916] 2026-11-30 22:40:43 · USER</summary>

```text
先收尾吧
```

</details>

<details><summary>[1924] 2026-11-30 22:40:56 · USER</summary>

```text
{"type":"shutdown_response","request_id":"shutdown-sc-fsy-1796049653750-dc220b60","approve":true,"reason":"No active turn; shutdown approved","from":"sc-fsy","timestamp":"2026-11-30T14:40:53.774Z"}
```

</details>

<details><summary>[1929] 2026-11-30 22:41:04 · USER</summary>

```text
{"type":"shutdown_response","request_id":"shutdown-sc-hqe-1796049659783-9bf63624","approve":true,"reason":"No active turn; shutdown approved","from":"sc-hqe","timestamp":"2026-11-30T14:40:59.816Z"}
```

</details>

<details><summary>[1931] 2026-11-30 22:41:08 · USER</summary>

```text
SC-01 已按 OVERRIDE 改判，报告已更新（`_分人验收\01_洪铭浩.md`）。

**先回答你的核对问题：54 条「记录」是有的，而且是可复核的，所以我判 PARTIAL。**
三层证据：
1. 逐条台账 —— `tmp/m1-gitleaks/report.json` 54 条，每条都带 `Commit`/`File`/`StartLine`/`RuleID`/`Fingerprint`（值已 REDACTED），能逐条定位到行。
2. 归属比对 —— `tmp/m1-gitleaks/verify.txt` 按 6 个（提交,文件）对记录键名与摘要比对，6 行全部 `hash-match package-old=0 server-current=0`。即「这 54 条属于哪个令牌、在哪些环境生效」的答案有据可查：**均不属于三令牌、也不在任何令牌环境生效**（全是测试固件 `content_key`、冒烟脚本 `key`、一条 `curl-auth-header`）；`05.md:34-47` 是同结论的叙述版。
3. 处置口径 —— `05.md:48`「处置方式等铭浩／协调员定，本次只盘点」+ OVERRIDE「只做盘点、不处理」。
**扣分点只有一个**：处置停在「待定/接受」，`.gitleaksignore` 基线没建、也没整改，54 条至今还是 54 条。所以是「前半句未达成 + 后半句已达成」→ PARTIAL，不是 FAIL。

**改判明细**
- #1 → **N/A**，证据直引决策卡原文（`知识卡片/决策/20261126-183039_OVERRIDE_旧令牌不停.md`，已核验 2026-11-26；该卡在团队知识库、仓库内无副本，我用交接包同文 `hmh_1130/15.md:3-8` 逐字核对后引用）。
- #2 → **PARTIAL**（如上）。
- #3 PARTIAL、#5 PASS 不动。**#4 我按你的「其余各条不动」仍判 FAIL**，但在证据里注了一句：它和 #1 一样是「新令牌已下发」为前提，若团队认定也属被决策挡掉，可一并改 N/A——那样 SC-01 = 66.7%、九卡 55.4%。要不要改，你定。

**重算结果**
- SC-01：5 条 = 1P/2Pa/1F/1N-A → **50.0%**（原 30.0%）
- 九卡合计（含 OVERRIDE 的 N/A，N/A 不计分母）：37 条，**11 PASS / 9 PARTIAL / 9 FAIL / 8 N/A**，分母 29，**加权 53.4%**（原 50.0%）
- 另一口径（N/A 一律算未达成，分母 37）：**41.9%**
- 两口径差 11.5 个百分点，全部来自那 8 条「非本人/被决策取消」；报告里两个数并列写，并注明对外引用别只报 53.4%。
- P0 四张（SC-01/02/03/07）50.0%（并入 SC-04 的五张口径 58.3%）；P1 四张 45.5%。

**三个最该补的验收条**（第 1 条已从「gitleaks 0 条」改成「把 54 条落成基线」）
1. SC-01 #2 收尾：把 54 条 fingerprint 写进 `.gitleaksignore` 并重跑出 0 —— 台账已经做实，缺的就是最后一步归档；**且这一步不碰任何令牌，与 OVERRIDE 零冲突**。
2. SC-03 #1+#2：CI 真跑一次（现零运行，且 04 套件 2 项先天失败注定首跑红）。
3. SC-07 #2：CHANGELOG 补 0.12.1 条目（顺手补 docs 交付说明的可复现命令）。
次席：SC-09 #2 deploy.sh 无备份无回滚。

**关于门禁 6：我和你的判断一致 —— 仍未通过，但要注明「有正式 OVERRIDE」。** 三点理由写进报告了：① 门禁是发版条件，问的是「包里有没有活密钥」，OVERRIDE 答的是「旧令牌要不要停」，判据不同，后者改写不了前者；② OVERRIDE 原文四句只涉及轮换/停用/401/staging.env，没有一句说「扫描可以不是 0」，扩用成门禁豁免属解释性扩张；③ 而且技术上不需要豁免 —— 54 条 0 命中三令牌，建基线后重跑就是 0 条，既满足门禁又不碰旧令牌。
建议门禁表写法：`gitleaks 0/6 → 不通过（54 条已定性为非令牌误报；OVERRIDE 仅免除轮换义务，不解除该门禁；建基线后重跑即可转绿）`。
另提醒一句：这 54 条只是**仓库历史**；9 个历史 zip 包里的**现行** api_token 值（`05.md:89-101`）不在门禁扫描范围内，属门禁之外、OVERRIDE 之内的独立暴露面，建议单列处置意见。
```

</details>

<details><summary>[1937] 2026-11-30 22:41:24 · USER</summary>

```text
收工前交三件余项，不用回复：

1) **数字口径提醒（唯一要你注意的）**：你总报告写的「30 条计分 / 15.0 / 50.0%」是 SC-01 OVERRIDE 修正**之前**的版本。落盘文件 `_分人验收\01_洪铭浩.md` 现为修正后：SC-01 = 50.0%（1P/2Pa/1F/1N-A），九卡 37 条 = 11 PASS / 9 PARTIAL / 9 FAIL / 8 N/A，分母 **29**、加权 **53.4%**；另一口径（N/A 算未达成，分母 37）**41.9%**。两边不一致只是分母差 1、得分差 0.5，不涉及任何判定变动——按你说的「不用再改 SC-01」，文件我不动了，你合并时按哪个口径统一一下即可，别让总报告与分人报告对不上。

2) **SC-08 与 sc-fsy 已对齐，不冲突**：她独立实跑判 4 条 = 0P/1Pa/3F/0N-A（12.5%），结论是「回退真做了、user_data 快照完全没做」，附 `test_hotupdate_version_manager.py` 36 passed 实跑证据。我保持 N/A（非本人），**汇总只取她那份**。若 `19.md` 九行总表要补一行，可直接写：「SC-08 回退侧已实现且 36 项测试通过／user_data 快照侧未实现（归冯思语，12.5%）」。她另报 `test_quality_gate.py` 18 passed（需 `--basetemp=/tmp/qg_temp` 规避沙箱 WinError 5）。

3) 除上述无其他未交付项。9 卡报告、证据链、门禁 6 定性都已在文件里；gitleaks 54 条的处置建议（建 `.gitleaksignore` 基线后重跑转绿，不碰令牌）也已写在该文件「关于门禁 6」一节，后续手工处理时可直接引用。

收工。
```

</details>

<details><summary>[1938] 2026-11-30 22:41:24 · USER</summary>

```text
{"type":"shutdown_response","request_id":"shutdown-sc-hmh-1796049608834-eb70005b","approve":true,"from":"sc-hmh","timestamp":"2026-11-30T14:41:23.969Z"}
```

</details>

<details><summary>[1943] 2026-11-30 22:42:58 · USER</summary>

```text
口径修正版已完成，同一路径覆盖更新：D:\Dev\StudyCheck\文件库\板块交付\20261130_汇总\_分人验收\05_黄君御.md（只读核验，未改任何文件、未 git 提交）

结构现在是：§1 测试实跑 → §2 PDF总表 → §3 PDF 逐卡 → §4 K1 事实 → §5 PDF 五卡合计 → §6 MD 追加 4 卡＋6 问（§6.0~6.6）→ §7 证据清单。两套分母分开，未合并。

## 你要的三个数字

**① PDF 5 卡（SC-41~45，26 条，0 PASS）**
- 含本期不做：**8.7%**（2.0/23，N/A 3）
- 剔除本期不做：**12.5%**（2.0/16，N/A 1）
- 分布：0 PASS / 4 PARTIAL（全在 SC-41）/ 19 FAIL / 3 N/A

**② MD 追加 4 卡＋6 问（17 条）**
| 卡 | 人日 | 条数 | P/PA/F/N | 通过率 |
|---|---|---|---|---|
| K1 MD 生成器 | 2 | 3 | 0/0/3/0 | **0%** |
| K3 智能替换 | 4 | 4 | 2/1/0/1 | **83.3%** |
| K5 备注中心 | 1.5 | 3 | 0/0/3/0 | **0%** |
| K6 单视频精确下发 | 2.5 | 5 | 0/0/4/1 | **0%** |
| 6 问回复 | 0.5 | 2 | 0/0/2/0 | **0%** |
| 合计 | 10.5 | 17 | 2/1/12/2 | **16.7%**（2.5/15） |
- 只算 4 卡（15 条）：**19.2%**（2.5/13）。分数全部来自 K3。

**③ K1 人工审题：未交付，0 条。** 四处口径一致——`K1_修复与单集验证报告_20261124.md:143`「逐字比对做不了…**将由我逐题自审**并标注不确定项」（将来时）；`mds_1130/02_相关源码/md_studio/K1_STAGE3_HANDOFF.md:13`「逐题人工比对和人工确认**尚未完成**」、`:29`「**再组织人工审题**；没有人工参考稿时明确标记逐字比对待完成」、`:36`「**也没有本轮成功的 39 集新 MD**」。全库无任何审题记录/标注件/不确定项清单。**生成与审题已拆成两条独立判定（K1 第 2 条 / 第 3 条），不用生成掩盖审题。**

## MD 追加部分的实核要点

- **K1 我拆成 3 条**而非 2 条：多了一条「落在**主项目 `md_builder.py`**」——因为原文写的是「主项目 md_builder.py 生成」，而这个文件**全盘不存在**（`find D:\Dev\StudyCheck -name "md_builder*"` 命中 0；`03_前端/learning/` 只有 md_parser/md_spec）。他本人 MD `:80` 也写「K1 代码…**尚需整理交付**」。39 集本身只做了 P001（报告 :141-142、handoff :12,29）。如果你要严格按你说的 2 条，把这条合进「39 集生成」，K1 变 2 条全 FAIL，通过率仍 0%。
- **K3 是唯一过半的卡，我给 83.3%**：3 修 2 拒有实据（`验收结果.json` `batch_repaired:3 / batch_manual:2`）、可审计对照表扎实（`修复前后对照表.csv` 21 列，含 old_url/new_url/source/reason/question_sha256_before/after，且 before==after 印证「只换链不动题」）。但：H2 正式字段联调判 N/A（H2 未产出）、单集草稿体检过的是 MDS 自带副本而非主项目体检器（PARTIAL）、`batch_md_emitted:false` 批量 MD 没出、L4 真实来源未接。
- **K5 = 0/3**：`02_后端/homework_web/` 无 `remark_center/`；`grep "延期至|延期自动备注"` 全仓命中 0；离线脚本仍在 `.tools/wechat-mcp-eval/`。他本人 `:55` 写「后台模块尚无可核查交付」。
- **K6 = 0/4**：版本基础设施（`AssignmentVersion` @ models.py:300、`urls.py:39/64/74`、`versions.py` 446 行）是 v0.7.0 就有的、**不是他的交付**；单集替换入口 `grep "replace_episode|single_episode|episode_patch"` 命中 0；`objects.create` 仅存在于 tests。他本人 `:63` 写「当前 MDS 的本地草稿尚未满足这项验收」、`:70` 写「`ready_for_publish` 不能作为下发成功证据」。
- **6 问 = 0/2，且有一个值得单独提的事实**：收件方黄恩琪 11-30 总结写「**H2 生产代码待黄君御 6 问回复后开工**；廖一涵 6 问已回」（`hq_1130/交付文档/工作总结-黄恩琪-20261130.md:17`），洪铭浩复核记录也写「生产代码卡在 12 问回复（等廖一涵 6 问、**黄君御 6 问**）」（`hmh_1130/12.md:38`）。两个第三方口径一致 → 不只是没交，还**实打实卡住了黄恩琪的 H2**，进而卡住他自己 K3 正式联调和 K6。0.5 人日的活，卡了 6.5 人日的下游。

## 一处仍需你定的旧口径
上次提的 SC-41 第 6 条仍为 PARTIAL（11 张检出但用的是自造样本，原件实测只 2 张错配 P008/P035）。报告里已写明「按原文严格口径应为 FAIL」。若改 FAIL：SC-41 → 21.4%，PDF 五卡 → 含本期不做 7.7%（1.5/23）、剔除 11.1%（1.5/16）。MD 那 17 条不受影响。
```

</details>

<details><summary>[1947] 2026-11-30 22:43:10 · USER</summary>

```text
{"type":"shutdown_response","request_id":"shutdown-sc-hjy-1796049656460-a82014be","approve":true,"reason":"No active turn; shutdown approved","from":"sc-hjy","timestamp":"2026-11-30T14:43:06.703Z"}
```

</details>

<details><summary>[1950] 2026-11-30 22:43:34 · USER</summary>

```text
先收尾停下来
```

</details>

<details><summary>[1953] 2026-11-30 22:44:25 · USER</summary>

```text
没有完全停下来
```

</details>

<details><summary>[1969] 2026-11-30 23:51:47 · USER</summary>

```text
继续工作
```

</details>

<details><summary>[2002] 2026-11-30 23:59:35 · USER</summary>

```text
我想根据现在汇总的东西，先并入主线，多个agen并行，先写方案，目标是把pdf全功能完善
```

</details>

<details><summary>[2018] 2026-12-01 00:01:26 · USER</summary>

```text
意思是结合目前，我把全部干了
```

</details>

<details><summary>[2021] 2026-12-01 00:02:23 · USER</summary>

```text
我的意思是我要全部干了，根据现在的汇总，然后用出方案，目标不变
```

</details>

<details><summary>[2031] 2026-12-01 00:03:13 · USER</summary>

```text
我本地也有ai知识库也可以读一读，什么东西都有
```

</details>

<details><summary>[2046] 2026-12-01 00:03:36 · USER</summary>

```text
验收水平照最高来写
```

</details>

<details><summary>[2061] 2026-12-01 00:04:53 · USER</summary>

```text
首先现在第一步我觉得是交叉对比分析核验，把分开做的东西串联到一起，我本地有服务器内网密钥和相关的所需所有东西，
```

</details>

<details><summary>[2072] 2026-12-01 00:05:47 · USER</summary>

```text
就是反正是workbuddy干，你可以先搜集你所需的资料什么的，自己看着办，然后出一套方案
```

</details>

<details><summary>[2073] 2026-12-01 00:06:13 · USER</summary>

```text
因为每个人独立做接口很乱要贯穿统一嘛
```

</details>

<details><summary>[2104] 2026-12-01 00:08:43 · USER</summary>

```text
傻瓜，先读读ai知识库，我们是可以不依赖别人独立开发的
```

</details>

<details><summary>[2124] 2026-12-01 00:10:24 · USER</summary>

```text
写一套ai干的方案啊
```

</details>

<details><summary>[2134] 2026-12-01 00:11:45 · USER</summary>

```text
你开始全量推进
```

</details>

<details><summary>[2148] 2026-12-01 00:12:20 · USER</summary>

```text
多agent跑
```

</details>

<details><summary>[2165] 2026-12-01 00:15:09 · USER</summary>

```text
T-F4 完成。`D:\Dev\StudyCheck\plans\` 下 24 份 `SC-xx-verify.md`，只新建文件，无 git 写操作。

## 数字
- 文件数：**24**（SC-01~09、11~13、15、21~25、31、33、34、41、42、45；已跳过 14/32/35/43/44）
- 总行数：**386**
- 验收行合计：**106 行**
- 每份固定结构：标题 + `> 负责人｜优先级｜复核人：自查｜创建：2026-12-01` + 7 列表头 + 验收行 + `## 备注`（含当前通过率 + 原文出处行号）

## 自测原始输出
```
$ ls plans/SC-*-verify.md | wc -l
24
$ grep -L "复核人" plans/*.md | wc -l
0
$ grep -c "待核" plans/SC-01-verify.md
5
$ git status --porcelain -uall plans/ | wc -l
24
```
注：`git status --porcelain plans/` 只出 **1** 行是因为 git 把未跟踪目录折叠成 `?? plans/`；加 `-uall` 展开才是 24。`git status -uall` 全仓只有 `plans/` 的 24 个新文件 + 别人的 `?? .gitleaksignore`，我没碰任何源码/CHANGELOG/docs。

## 验收标准来源
全部抄自 `sc_split/01_洪铭浩.md`…`05_黄君御.md` 原文，每份备注里标了出处行号（如 `sc_split/03_冯思语.md:6`）。**没有一张卡出现「原文待补」**——24 张都有原文可抄。

## 需要你知道的 3 处判断（我没有造条目，但拆分口径要你点头）
1. **有 9 张卡原文验收是整段未编号**（SC-06/07/21/22/23/24/25/31/34/42/45 中的多数），我按原文的分号/并列宾语/逐项列举拆行，行数对齐 §二 总表的「条数」列，除 SC-24 差 1 条（总表 5、原文只拆出 4，见下）。每份备注写了「拆分说明」。
2. **SC-24 唯一对不齐**：总表记 5 条，原文验收只有 3 个判据（ID 检查通过／三种窗口宽度截图无错位／文字说明让学生不看文档就能懂（找 2 名学生试用并记录）），我拆成 4 行，第 5 条没有原文可抄，故未补，已在备注写明「差 1 条待主控核定，未自造条目」。要不要我按「找 2 名学生试用」「记录」再拆一行凑 5？
3. **SC-31 的 7 条**按「docs/metrics.md 八字段要求 + 5 个必覆盖指标 + 剩余/风险 + 金标准复算」拆；**SC-41 的 7 条**按「11 张卡不匹配 + 6 条反例各一个测试」拆；**SC-34 的 5 条**按「错误率/Top10/趋势/受影响学生数 + 灰度问答」拆。三者与总表条数一致。

## 其他
- 「操作」列没留空，能写的都填了可直接跑的命令（如 `gitleaks detect --log-opts=--all`、`python manage.py check --deploy`、`grep -rn "D:\\\\Dev" --include=*.py .`），核不准的写成了人工核对步骤（如「干净机计时」「后台订阅号检索」）。
- 备注里附了进度报告 §10 的口径提示，避免复核人重复踩坑：SC-01 #1 判 N/A（OVERRIDE 冻结轮换）、SC-13 以新包 `dbcb1c7` 的 2.5/4 为准（底稿 12.5% 是旧时点）、SC-15 判 N/A（非廖的活）、SC-21/25 严格口径、SC-23 分母归黄恩琪只计一次、SC-04 只计洪半边、SC-41 第 6 条目标需更正为 2 张。
- 生成脚本放在仓库外（`2026-11-24-21-24-11/gen_verify_cards.py`），未进仓库，方便你复核口径或整批重生成。
- 门禁 8「本版所有卡有 verify.md 且结论通过」现在只到「文件齐、结论全待核」这一步，离「结论通过」还差人工复核，别把它算绿。
```

</details>

<details><summary>[2172] 2026-12-01 00:16:20 · USER</summary>

```text
T-F3 完成。三个新文件，无任何 git 写操作，无任何 .py/.html/.js 改动。

## 交付
- `docs/contracts/client_event.md` — 165 行，ClientEvent 顶层 **12 字段** + payload 分类型键表 + LogPackage 8 字段 + FeedbackTicket 10 字段
- `docs/contracts/repair_queue.md` — 160 行，`items[]` **11 字段**（`grep -c "^| \`"` = 11 ✅），另有顶层 7 字段表与 2 个「不计入 11」的附加字段（old_url / duration_seconds，K6 预校验用）
- `docs/contracts/assignment_version.md` — 152 行，`AssignmentVersion` **10 字段** + `snapshot` **21 键** + K6 单视频下发信封 9 字段

## 自测原始输出
```
$ ls -l docs/contracts/
-rw-r--r-- 11119 assignment_version.md
-rw-r--r-- 12750 client_event.md
-rw-r--r-- 10488 repair_queue.md
$ wc -l docs/contracts/*.md  → 152 / 165 / 160
$ grep -c "contract_version" docs/contracts/*.md  → 各 1
$ grep -c "^| \`" docs/contracts/repair_queue.md  → 11
$ git diff --name-only  → 空（三个文件均为 untracked，未动任何已跟踪文件）
$ git status --porcelain → ?? docs/contracts/（另有 ?? .gitleaksignore、?? plans/ 是队友的）
```
client_event 必需字段全部在内：event_type 5 次、student_id 8、machine_id 4、correlation_id 6、dedup_key 3、fingerprint 2。

## 两套 ClientEvent 的语义冲突（共 13 条，已写进 §6 裁决表）
最需要你关注的三条：

1. **限流值差 16 倍**：廖版写「单 student_id 500/小时」，洪版 `settings.py:192` 默认 `TELEMETRY_MAX_EVENTS_PER_HOUR=30`，且限流键是 `machine: > student: > ip:` 三级（不是只按 student）。我按实现写「默认 30，要 500 改环境变量」。
2. **响应体不兼容**：廖版 `{"ok", "accepted", "duplicates", "rejected"}`，洪版实际返回 `{"accepted", "deduped", "received"}`，且没有逐条 `rejected` —— 字段错误是**整批 400**，不是「坏的挑出来、好的照收」。客户端若按廖版写解析会全挂。
3. **认证**：廖版「未登录可报」，洪版强制 `Authorization: Bearer <TELEMETRY_API_TOKEN>`（无令牌 401、未配置 503）。我裁决为「无 Django session，但必须有客户端令牌」，两者不矛盾，但必须写死，否则联调第一分钟就撞。

次要的：`student_id` 廖版必填 / 洪版可空（按你的裁决取可空）；`dedup_key` 廖版必填 / 洪版缺省服务端生成 `gen-<uuid>`；`assignment_id` 长度 64 vs 128、`machine_id` 64 vs 128（均取 128）；`fingerprint` 只有洪版有，我补了一条「**不得当幂等键**」（同异常报 10 次要留 10 条，只聚合计数）——这是 `models.py:23-25` 注释里已踩过的坑。

## 两处需要你拍板
1. **`repair_queue.md` 的版本号两层结构**：首行按你的格式写 `studycheck.repair_queue.v1`，但载荷里 K3 硬校验的 `schema` 必须逐字符等于 `studycheck.video_repair_queue.v1`（`md_repair.py:135` 等值比较）。我在 §1 明确了两者是「文档版本 / 载荷版本」两层、冲突以 `schema` 为准。若你希望首行直接写成 `studycheck.video_repair_queue.v1`，一句话我就改。
2. **11 vs 13 的来源**：任务卡点和 `docs/h2_repair_queue_contract.md` 都指向的正式版**在仓库里不存在**（`docs/` 下只有 `cloud.md` 和 `交付包生成规范.md`），唯一存在的是 `draft_H2清单契约_v1.md`，而它首页已标注「已作废」，且正文写的是 **13 个核心字段**（11 核心 + old_url + duration_seconds）。我按你的裁决取 11 个核心、把 old_url/duration_seconds 降为「附加字段，不计入 11」，这样两边都能对上。另外 `md_repair.py` 和 `dashboard/error_analytics.py` 也都不在本仓库，实现落点里我按 draft 的行号引用并标注了「不在本仓库」，供 T-B1 校对。
```

</details>

<details><summary>[2183] 2026-12-01 00:17:54 · USER</summary>

```text
T-F2 完成。只改 `CHANGELOG.md`，无任何 git 写操作。

## 数字
- `git diff --name-only` → `CHANGELOG.md`（仅此 1 个）
- `git diff --stat` → `1 file changed, 32 insertions(+)`，0 删除，无全文件重写（39031 → 45729 B）
- 换行：CRLF 0 / LF 122，全程未变

## 加了什么
1. **0.12.1 正式条目**（1 行，发布）：tag `v0.12.1`=`fe16ef1`（11-21 17:55），六路修复（更新器抢临时名/计时饿死/自查索引截断/死链卡顿/片长回填/同步弹窗）+ 当晚三项补修（体检防清零/自查守卫补洞/yt-dlp），版本三处一致，产物 166,387,523 B `6d0ca0ac…52a5c006`、178,806,232 B `1ff2fe11…9aa25845`，构建 11-21 18:09。依据 `06_运维/CHANGELOG_ENTRY_v0.12.1_20261121.md` + `RELEASE_NOTES_v0.12.1.md`，未编数字。
2. **`## 0.13.0（进行中）` 段**（31 行）：首行**状态：未发布**（VERSION 仍 0.12.1、无包、manifest 未生成）；9 行范围表（telemetry SC-04b / 设备令牌 SC-05 / CI / make_manifest / 按时率洞察 / 生产安全+备份 / SC-15 通道 / 抖音修复 / R1 收尾）+ 已知未闭环 7 条 + 回滚方法。

## 两处位置偏离（有理由，需你确认）
- **0.12.1 没放在表头正下方**：表里已有 11-25、11-24、11-23 三行，把 11-21 插到最上面会破倒序。已放在 11-23 行之下、11-20 v0.12.0 之上。
- **0.13.0 段插在主表 `---` 之后、`## 历史记录（2026-11-05 之前）` 之前**，没放到全文最后一行，避免"进行中"排在远古历史下面。

## 一个事实更正
任务里说"CHANGELOG 是 CRLF"已过时：`2504453` 起 `.gitattributes` 把 `*.md` 归一为 LF，当前文件 0 个 CRLF。我保持 LF，diff 才只有 32 行。

## 自测原始输出
```
ok          # grep -q "0.12.1"
ok          # grep -q "0.13.0"
head -12 → 表头 3 行（`| 时间 |` / `|---|` / 首行 11-25）完好
CHANGELOG.md | 32 ++++++++++++++++++++++++++++++++  1 file changed, 32 insertions(+)
CRLF 0 LF 122 bytes 45729
```
```

</details>

<details><summary>[2188] 2026-12-01 00:18:35 · USER</summary>

```text
两条裁决已执行，三份契约改完。另外已把 6 处字段口径变化直接同步给 r1-repairqueue（T-B1 若按作废版写会全部打回）。

## 一、`repair_queue.md` 重写（231 行）
首行按你的裁决只留一层，带引号：
```
contract_version: "studycheck.video_repair_queue.v1"
```
正文里不再出现"文档版本/载荷版本"双层说法，也删掉了那个"冲突以 schema 为准"的解释——一个字符串一个来源。

**字段 15 个**（`grep -c "^| \`"` = 15，正好等于字段数）：必填 14 全进正式表，`old_url` 与 `duration_seconds` **不再降级为附加**，`other_bvids` 单列为唯一可选字段，`confidence` 放进 §3.3 标注"不计入 15"。

`client_event.md` 三条裁决的落地：限流写成「默认 30，环境变量可调；廖版 500 是设计值未落地，以代码为准」；响应体加了一段独立告警块，明确「批量中任一条非法则整批 400，不返回逐条 rejected」；认证拆成「令牌 ≠ 登录态」——不要求 Django session，但必须有 Bearer 令牌。`assignment_version.md` 无需改动（152 行）。

自测：152 / 169 / 231 行，版本键各 1，`repair_queue` 字段行 15，`git diff --name-only` 只有 `CHANGELOG.md`（r1-changelog 的，不是我的）；我的产出全部是 `docs/contracts/` 下三个新文件。另外 `docs/h2_repair_queue_contract.md` 已是 `A`（新增暂存）状态，确认到了。

## 二、重读正式版后，与作废版的其他不一致（按对 T-B1 的重要度排序）

**会直接改实现的（6 条）**
1. **字段数 13 → 15**：草案是「11 核心 + old_url + duration_seconds」，正式版是「11 − status + 5 = 15」，必填 14 + `other_bvids` 可选。差别不只在数字——草案把 `reason_codes_extra` 列为**可选**，正式版升为**必填**（可为 `[]`，不得 `null`、不得省略键）。这一条草案和正式版方向相反。
2. **`sample_event_ids` 的元素**：草案写"指向 H2 原始事件表主键"，正式版明确是 **`dedup_key`**（附录 B.1）。T-B1 若照草案取自增主键，K3 抽证会全查不到。
3. **`group_id` 规则**：草案只说"H2 聚合分组 ID，K3 不校验"，没给规则；正式版写死 `VID-{assignment_id}-{bvid}-p{p}` 且**不得含 `reason_code`**。任务卡里标为"有争议"的那条，正式版已裁决（附录 B 裁决 2）。
4. **`affected_students` 下界**：草案 ≥1 → 正式版 **≥0**，`0` 表示仅巡检触发、无真实学生受影响。正式版 §B 补记承认这是草案起草时的口径错误，以生产方为准。
5. **时间格式**：草案只写"带时区"，正式版**固定 `+08:00`、禁止 `Z`**（裁决 4）。这是最容易在代码里踩的：`datetime.isoformat()` 默认出 `+00:00`。
6. **`status`**：草案 §3.3 也禁了 status 进清单，但没说明它来自哪里；正式版裁决 1 讲清了——H2 官方 11 字段里 `status` 是**条目必填**，正式版把它从条目删除，并给了中文三值 → 英文六值的单向映射表（`待修复`→`pending`、`需人工`→`manual_required`、`已修复`→`published`）。关键点：**`staged` 在三值里没有对应**，这正是必须删 status 的深层原因——她的三值模型装不下 K3 的唯一产出态。

**不改实现但会误导排障的（4 条）**
7. **`old_url` 的性质**：草案是"建议 K3 加断言，列入待拍板第 3 条"；正式版是**已定的契约级硬约束 + P0 改码**，且规定不一致时"拒该条、落 `manual_required`、内部记 `url_mismatch`、**绝不允许按工程值静默修正**"。
8. **`queue_kind`**：草案说"只用于路由，代码层零强制力，建议 K3 加校验"；正式版升为 **P0**，并且额外规定失败方式——必须点名 `queue_kind`，**禁止退化为「bvid 解析失败」**（否则排障方向被完全带偏）。
9. **`synthetic_wrong_part`**：草案说"仅限测试、靠默认 `False` 拦"；正式版升级为 **P0：从公开签名删除 `allow_synthetic_reason_codes` 参数**，理由是"默认值不是强制力，参数躺在签名里就是合法后门"。
10. **K3 改码清单**：草案完全没有 §11；正式版有 7 条明码清单，3 条 P0（`old_url` 断言、`queue_kind` 校验、删 synthetic 后门）。

**新增的一节（草案没有）**
11. **§9 分批投递建议**：按 `reason_code` 分 A/B 批。根因是 `md_repair.py:223` 的 `if changes and not manual:` —— 一条已删视频会把同批 40 条可修复条目一起拖进人工。正式版自己标注"强烈建议，非硬约束"，且说明若 K3 做了 §11 #5 逐条产出，这条建议收益归零。

## 三、一句提醒
正式版 §10.4 写明「11 → 15 不算破坏性变更，因 v1 尚无真实清单投产；**v1 首次投产之后**，任何必填字段增删改一律升 v2」。这条对 T-B1 是时间窗：现在改字段还便宜，第一次真投之后就锁死了。建议让 r1-repairqueue 在投产前把 15 字段表一次性对齐，别留"先跑通再补"的口子。
```

</details>

<details><summary>[2197] 2026-12-01 00:19:03 · USER</summary>

```text
SC-02 版本一致性核实完成，产出 `docs/evidence/SC-02/version-consistency.txt`（51 行 / 2,732 B / LF）。只读，未改任何版本号文件与产物。

1. **三处一致，均 0.12.1**：`_build_version.py` 的 `APP_VERSION = "0.12.1"` / `03_前端/VERSION` = `0.12.1` / `update_manifest.json` `version` = `0.12.1`。无少数派，不需要按 F02 真源纠正。
2. **portable 字段非空**：`portable_url` = 服务器 `.../StudyCheck-v0.12.1-portable.zip`，`portable_fallback_url` = GitHub Release v0.12.1，`portable_sha256` = `1ff2fe11…9aa25845`，`portable_size_bytes` = 178,806,232。
3. **实算 sha256 全对齐**：`release安装包/StudyCheck-v0.12.1-portable.zip` → `1ff2fe11…9aa25845`（= manifest `portable_sha256`）；`StudyCheckSetup-v0.12.1.exe` → `6d0ca0ac…52a5c006`（= manifest `sha256`）。字节数 178,806,232 / 166,387,523 与 `ls -l` 一致。
4. **顺手补了门禁 2 的第四项**：包内 `system/version.json` = 0.12.1（2108 条目，读自 zip 中央目录），三处之外也对上；另记 manifest 无 `channel` 字段（SC-15 才引入），无碍。
5. **只读核对**：`git diff --name-only` 仍只有 `CHANGELOG.md`；版本文件零改动；新增仅 `docs/evidence/SC-02/version-consistency.txt`（未跟踪）。附注：`docs/h2_repair_queue_contract.md` 显示为已 staged（A），不是我做的，提醒你留意有队友执行了 `git add`。

一句话结论：**三处一致 + 包内标记 + 两个产物 sha256 全对齐**，门禁 2 可标为通过。
```

</details>

<details><summary>[2216] 2026-12-01 00:24:33 · USER</summary>

```text
T-B1 完成。三条产出全部落地，无 git 写操作，未碰 selectors.py / urls.py / settings.py / error_analytics.py（该文件不存在，见下方"环境偏差"）。

## 0. 先说一个必须先对齐的口径：不是 11 字段，是 15

任务卡写"11 字段"，但仓库里的**正式契约**（`docs/h2_repair_queue_contract.md`，766 行，2026-11-30 拍板定稿）§3 开头明确写：

> 共 **15 个字段：必填 14 + 可选 1**……「口径推导：H2 官方 11 字段 − 删除 `status`（裁决 1）= 10，+ 新增 5 = 15」

附录 B 全文就是对 H2 那 11 字段的逐字段对账与四条裁决。我按**定稿契约**实现（15），并已验证 H2 原始 11 字段去掉 `status` 后的 10 个**全部**是 15 的子集（输出里一个不缺）。`docs/contracts/repair_queue.md`（r1-contracts 已写）也是 15 字段，两边一致。
→ **验收脚本请按 15 校验**，写成 11 会误判。这是任务卡与定稿契约之间的文档滞后，不是实现偏差。

## 1. 15 个字段名（逐条，契约 §3.1 / §3.2 顺序）

必填 14：
1. `assignment_id` 2. `group_id` 3. `course` 4. `bvid` 5. `p`
6. `reason_code` 7. `reason_codes_extra` 8. `uploader` 9. `affected_students`
10. `first_seen` 11. `last_seen` 12. `sample_event_ids` 13. `old_url` 14. `duration_seconds`

可选 1：
15. `other_bvids`（缺省 `[]`，我恒定输出，保证 key 集合稳定为 15）

`confidence` 是"可选注解、不计入 15"，**默认不输出**，避免 key 集合变成 16 触发全等校验。

H2 原始 11 → 本契约的差异（附录 B）：删 `status`（裁决 1，状态只留服务端表）；`group_id` 改规则（裁决 2）；新增 `old_url`/`duration_seconds`/`uploader`/`reason_codes_extra`/`other_bvids`。

## 2. `group_id` 歧义：契约写清了，照抄，不是我的选择

契约 §3.1 #2 与 §5.1 第 5 条、裁决 2 三处都写死：

> `VID-{assignment_id}-{bvid}-p{p}`，**不得含 `reason_code`**

理由是含码后主因/附加原因互换会让 ID 在两批之间漂移，且同集双原因会生成两个 ID、`affected_students` 重复统计。
实测无一条 `group_id` 含 `invalid_video_link` / `video_unavailable` / `non_video_direct_link` → `VALIDATION_ERRORS: NONE`。

## 3. 产出文件

- `02_后端/homework_web/dashboard/repair_queue.py`（新）
  - `build_repair_queue(events, max_groups=10) -> list[dict]`：纯函数，**零 Django 依赖**（实测 `django_imported_on_module_load: False`），输入兼容 `ClientEvent` 实例与 fixture dict
  - `build_queue_document(...)`：出契约 §2.1 的 7 个顶层键
  - `python -m dashboard.repair_queue --sample=... --out=... [--course=] [--max-groups=]`
  - 内部：`group_key_of` 校验 `(assignment_id, bvid, p)`、`reason_of` 三值白名单、`_to_cn_iso` 统一 `+08:00` 且禁 `Z`、主因按 §5.2 优先级
- `02_后端/homework_web/dashboard/tests_repair_queue.py`（新，10 例，纯 pytest 无需 DB/pytest-django）
- `02_后端/homework_web/fixtures/h2_error_fixture.json`（新，234 条 / 14 组 / 无 BOM）

**环境偏差（重要）**：任务卡让读的 `dashboard/error_analytics.py` 与 `_video_top`/`_software_top`、`fixtures/h2_error_fixture.json`、`docs/H2_待修复清单_11字段原文.md` **仓库里都不存在**；`docs/h2_repair_queue_contract.md` 开工时只在 git index 里（工作区无文件），我是 `git show :docs/...` 读的，00:16 才被别的 agent 落盘。所以 fixture 我按契约字段自己造了 234 条（14 组，覆盖三种原因码、多原因码、空 uploader、`duration_seconds=0`、以及超过 10 组触发截断）。

组数上限：契约未定义 "other" 桶（合成桶没有合法 bvid/p，会直接触发 K3 整份拒收），故**只截断不合并**，按 `affected_students` 降序取前 10；全量组数不丢，`max_groups=None` 可全出，CLI 会把 `groups_total` 与 `groups_exported` 都打出来。

## 4. 原始输出
```

</details>

<details><summary>[2230] 2026-12-01 00:25:16 · USER</summary>

```text
r1-repairqueue 已确认 T-B1 实现与契约对齐（`ITEM_REQUIRED_FIELDS` 14 + `ITEM_OPTIONAL_FIELDS` 1 = 15 键，`group_id_of()` 无原因码，我核了源码，属实）。

需要你做一个决定：**任务卡 T-F3 的 V3 判据现在必挂，但文件是对的。**

```
文件现状：grep -c "^| \`" docs/contracts/repair_queue.md  →  15
任务卡原文：V3 ... → 11
```

15 是你上一轮裁决的结果（正式版 15 字段），所以这不是我的偏差，是**判据没跟着裁决改**。修法只有两种，我倾向第一种：

**A（建议）：改任务卡判据。** 把 V3 那一行替换为：

```
- V3 `repair_queue.md` 的字段行数 = 15（必填 14 + 可选 1）：`grep -c "^| \`" docs/contracts/repair_queue.md` → `15`
```

理由：判据是"用来验契约字段数"的手段，字段数已经由裁决变成 15，手段就该跟着变。而且 15 这个数字现在有两条独立佐证——文件里 `grep` 数出来是 15，`dashboard/repair_queue.py` 的 `ITEM_FIELDS` 也是 15 个，契约与实现互为印证。11 是作废草案的残留。

**B（不建议）：在 `repair_queue.md` 正文补一行"本处 grep 应为 15"。** 这是把校验脚本的 bug 写进规范文档，下一个读契约的人会以为"grep 口径"是接口约定的一部分。我不建议，也没做。

任务卡在 `文件库/板块交付/20261130_汇总/R1_任务卡_20261201.md` 的 T-F3 一节，属于你的派发件，我没动。你说一句"改 A"，我就直接改那一行（只改这一行，不碰其他卡）；或者你自己改，我这边不需要再等。

顺带一条给 T-B1 的风险提醒（已发 r1-repairqueue，你知悉即可）：他 `_old_url_of()` 在拿不到工程值时**合成** `https://www.bilibili.com/video/{bvid}/?p={p}`。而 `old_url` 是逐字节一致的 P0 硬约束，工程里真实 `episode.url` 可能是 `?p=5` 前无斜杠、带 `&t=0`、带 `?vd_source=` 或 `http://`——差一个字符就判 `url_mismatch` 整条退回。**凡是走合成兜底的条目，大概率在下游成批退回，且退回原因看起来像"H2 数据脏"**，实际是兜底策略造成的。建议他在兜底分支打 warning 日志（带 group_id），并优先从 `source_markdown` 的 `- P5 https://...` 原文里取 URL。这不改契约，但要进 T-B1 的验收关注点。
```

</details>

<details><summary>[2243] 2026-12-01 00:26:05 · USER</summary>

```text
已按 766 行正式版核对完毕：**实现本来就是照它写的**（开工时该文件只在 git index 里，我用 `git show :docs/h2_repair_queue_contract.md` 读的全文，没碰过 13 字段的作废草案）。所以六处必改**一处都不用改代码**，我只补了 3 条针对性测试 + 1 段出处说明，测试 10 → 13 例。

## 最终字段列表（逐条，可直接对契约 §3.1/§3.2）

必填 14（顺序同契约）：
1. `assignment_id` — string
2. `group_id` — string，`VID-{assignment_id}-{bvid}-p{p}`
3. `course` — string
4. `bvid` — string
5. `p` — integer（≥1，输出前已排除 bool）
6. `reason_code` — string enum（三值主词表）
7. `reason_codes_extra` — array<string>，**必输出 `[]`**，非 null
8. `uploader` — string（允许 `""`，键不省）
9. `affected_students` — integer（**≥0**）
10. `first_seen` — string，`+08:00` 结尾
11. `last_seen` — string，`+08:00` 结尾，≥ first_seen
12. `sample_event_ids` — array<string>，1–20，元素取 **`ClientEvent.dedup_key`**
13. `old_url` — string，**原样透传不归一化**
14. `duration_seconds` — integer（≥0，0 合法）

可选 1：
15. `other_bvids` — array<string>，恒定输出 `[]`

`confidence` 按 §3.3 是可选注解、不计入 15，**默认不输出**，故每条 key 数恒为 15（不会变 16 触发全等校验）。
条目里**无 `status`、无 `first_seen_at`**（实测 `NO_STATUS: True` / `NO_FIRST_SEEN_AT: True`）。

## 六处必改的逐条核对（全部原本就满足）

1. 15 字段 → `TOTAL_KEYS: 15 | eq_15: True`，`REQUIRED_14_PRESENT: True | count: 14`
2. `reason_codes_extra` 必填且为 `[]` → `EXTRA_IS_LIST_NOTNULL: True`
3. `affected_students ≥ 0` → `AFFECTED_GE_0: True`；fixture 里刻意留了一组只有 1 条事件、无 student_id 的组，导出 `affected_students=0`，按 §3.1 #7 排在批次末尾
4. `group_id` 不含原因码 → `GID_FORM:OK`（逐条比对 `VID-{aid}-{bvid}-p{p}`，并断言三个原因码字符串都不出现在 group_id 里）
5. `sample_event_ids` 取 `dedup_key` → 代码 `_as_text(_get(event,"dedup_key")) or _as_text(_get(event,"fingerprint"))`，只在 dedup_key 缺失时才退化
6. 时间 `+08:00` 禁 `Z` → `TIMES_PLUS8: True`，序列化层统一 `astimezone(TZ_CN).replace(microsecond=0).isoformat()`，`generated_at: 2026-12-01T00:25:40+08:00`

三条硬约束也核了：
- `status` 绝无 → `NO_STATUS: True`
- `old_url` 不做任何归一化 → 取值只 `.strip()` 首尾空白，不补斜杠、不重排 `?p=`、不 `urlencode`；新增用例用 `...?p=5&t=10` 断言逐字节相等
- 三元唯一 → `TRIPLE_UNIQUE: True`；新增用例 `test_assignment_bvid_p_is_unique_across_whole_queue` 直接断 `len(triples)==len(set(triples))`（任务卡 V4）

`error_analytics.py` / `_video_top` / `_software_top` 都不在本仓库，**我没有 import 任何既有聚合函数**，聚合在 `repair_queue.py` 内本地实现，文件头已注明"待 T-A1 接真实数据源，本模块无需改动"。

## 原始输出

```
$ python -m pytest dashboard/tests_repair_queue.py -q
.............                                                            [100%]
13 passed in 0.06s
```

```
$ python -m dashboard.repair_queue --sample=fixtures/h2_error_fixture.json --out=$TEMP/h2_queue2.json
events=234
groups_total=14
groups_exported=10
fields_per_item=[15, 15, 15, 15, 15, 15, 15, 15, 15, 15]
dedupe_max_per_key=1
```

```
SCHEMA: studycheck.video_repair_queue.v1 | eq_v1: True
CONTRACT_VERSION_EQ_SCHEMA: True
REQUIRED_14_PRESENT: True | count: 14
OPTIONAL_1_PRESENT: True
TOTAL_KEYS: 15 | eq_15: True
NO_STATUS: True
NO_FIRST_SEEN_AT: True
EXTRA_IS_LIST_NOTNULL: True
TIMES_PLUS8: True | generated_at: 2026-12-01T00:25:40+08:00
AFFECTED_GE_0: True
OLD_URL_PRESENT_ALL: True
DURATION_GE_0: True
TRIPLE_UNIQUE: True | items: 10 | <=10: True
GID_FORM:OK
```

## 本次增量改动（仅这两个文件，无新增）
- `dashboard/repair_queue.py`：只改文件头 docstring，补"聚合本地实现、不 import 既有聚合、待 T-A1 接真数据源"
- `dashboard/tests_repair_queue.py`：+3 例（`affected_students=0`、三元唯一、`old_url` 不归一化）→ 13 例

仍待你定的一点：验收 V2 的脚本按 **15** 个 key 写（任务卡原文写 11，与定稿冲突）。`r1-contracts` 的 `docs/contracts/repair_queue.md` 也是 15，两边一致。
```

</details>

<details><summary>[2247] 2026-12-01 00:26:14 · USER</summary>

```text
T-F1 完成。门禁已 0，但**基线行数是 57 不是 54**，原因如下，需你拍一下。

## 1. 54 条是否全抽到
是，54/54 全抽到、无一缺失、无重复：
- 来源 `tmp/m1-gitleaks/report.json`，54 条 `Fingerprint` 全 unique
- 构成 53 `generic-api-key` + 1 `curl-auth-header`，4 提交 / 4 文件，与 PIT-011 一致
- 逐条比对：`M1 54 条全在 = True (缺失 0 条)`

## 2. 为什么最终 57 行
无基线实测 **57 条**（不是 54），多出 3 条：

```
788b3eaa...:源码工作区/.../03_前端/tests/test_duration_repair_flow.py:generic-api-key:108
788b3eaa...:源码工作区/.../03_前端/tests/test_duration_repair_flow.py:generic-api-key:276
788b3eaa...:源码工作区/.../03_前端/tests/test_duration_repair_flow.py:generic-api-key:308
```

- 来自提交 `788b3eaa`「wip: 保存 11-29 duration 修复未提交改动与 H2 契约草稿」，**2026-12-01 00:12**（M1 之后新增），分支 `dev/muse-fix-duration-20261129`
- match 值 `content_key": "c.md_[REDACTED]"`，与 M1 那 54 条**同一个假值**，同一个测试文件族，同样性质（测试固件）
- `--log-opts=--all` 覆盖所有分支，这 3 条必进门禁统计 → 只写 54 行时门禁仍是 3 条，转不绿

所以我按"让门禁归零"的目标写成 **57 行 = 54（M1 台账）+ 3（上列同值固件）**。若你坚持机器判 V2=54，删掉末尾 3 行即可，但门禁会回到 3 条，除非先把 `788b3eaa` 移出历史。**这 3 行我已确认不含真令牌，加进去风险为零；即使该 wip 提交被 rebase 掉，多出的 3 行也只是无效条目。**

## 3. 自测原始输出
```
V2 grep -c . .gitleaksignore = 57
M1 54 条全在 = True (缺失 0 条, 总行 57 )
V1 重扫 = 12:25AM INF scanned ~123679987 bytes (123.68 MB) in ...s
          12:25AM INF no leaks found
  -> 0 条
V3 git status 中 staging.env = 0
git diff --name-only | wc -l = 0   （无任何已跟踪文件改动）
```

改前（无基线，临时移走 `.gitleaksignore` 扫完即还原）：
```
12:24AM INF 71 commits scanned.
12:24AM INF leaked ~123679987 bytes (123.68 MB)
12:24AM WRN leaks found: 57
```

## 4. 新增文件
- `.gitleaksignore`（仓库根，57 行纯 Fingerprint，UTF-8 无 BOM，无注释）
- `docs/evidence/SC-01/gitleaks-before.txt`（57 条原始输出 + 逐条指纹 + 与 M1 台账的差异说明）
- `docs/evidence/SC-01/gitleaks-after.txt`（0 条原始输出）
- 未提交，等你统一 commit

## 5. 阻碍 / 需要注意
- gitleaks 不在 PATH，用的是仓库里自带的 `tmp/m1-gitleaks/gitleaks.exe`（8.30.1）。**验收脚本别写 `gitleaks` 裸命令，会 command not found。**
- 踩到一个坑（建议记进 PIT-011）：`gitleaks ... -i <不是 .gitleaksignore 的文件>` 不会覆盖基线，它**仍然读 `<source>/.gitleaksignore`**。我一开始据此得出"M1 的 54 条不可复现"的错误结论，后来把基线文件真移走才拿到真实 57 条。以后做改前/改后对照，必须真的把基线文件移走，不能靠 `-i` 指空文件。
- 仓库 HEAD 期间被别人推进过（ddbcbe2 → 6e052c2，71→72 提交），证据文件里记的是扫描当刻的 HEAD。
- 未碰 `staging.env` / `receiver/config*.json` / 任何 token 文件，未轮换令牌，未做任何 git 写操作。
```

</details>

<details><summary>[2263] 2026-12-01 00:27:00 · USER</summary>

```text
`docs/contracts/OPEN-ISSUES.md` 已写完，**154 行**，契约正文一行未动（`git status` 对 `docs/h2_repair_queue_contract.md` 无输出；你的提交 `6e052c2` 保持不变）。

## 一、你说"问题比兜底策略更深"，我找到了更硬的证据

三条，按杀伤力排序：

**1. 契约自己的示例，H2 结构上就产不出来。** §2.4 第 3 条（`non_video_direct_link`）的 `old_url` 是 `https://space.bilibili.com/123456789/channel/collectiondetail?sid=998877`，而该条 `bvid=BV1zz411c7mF`、`p=2`。**从 `(bvid, p)` 无论怎么合成，都得不到一个 `space.bilibili.com` 的合集页 URL。** 这不是实现缺陷，是契约内部不自洽——官方示例里就躺着一条不可能满足的值。

**2. 更糟：`non_video_direct_link` 这个原因码**，按 §4 的定义就是「链接压根不是视频」，而工程里 `episode.url` 在该场景下恰好就是那个坏链接（合集页）。所以 H2 合成值（视频分P形态）与工程值（合集页）**必然不同**，逐字节断言**必然失败**。契约把最常见的一类问题，写成了必然被自己拒收的条目。这一条我在方案里补了子规则，否则方案 1 也一样会误杀。

**3. `duration_seconds` 有 `0` 这个逃生口，`old_url` 没有。** H2 拿不到时，时长可以合法说"不知道"（`0`），URL 却没有空值语义——**只能编一个**。契约把一个"必须诚实"的字段，设计成了"只能作假"的字段。

## 二、两个方案各自要改哪几条

**方案 1（规范化）——改 4 处正文 + 1 处实现，同一次提交：**
| 位置 | 改成 |
|---|---|
| §3.1 #12 取值域 | 「规范化后等值」+ 指向规范化口径；补 `non_video_direct_link` 允许空串 |
| §3.6 全节 | 补「数据来源」小节：H2 由 `(bvid,p)` 合成，**不得反查工程文件** |
| §8.4 自检清单 | `逐字节一致` → `能过 normalize_video_url()，且非 non_video_direct_link 时 (bvid,p) 与条目一致` |
| §11 #1 条 | 逐字节 `!=` → 两侧先规范化再 `!=`；**8–12 行 → 15–20 行 + 7 个用例** |

**方案 2（保留逐字节 + 反查 `source_markdown`）——改 2 处正文 + 1 个新通道：**
§3.1 #12 补一句"来源为工程 MD 原文"、§3.6 补数据来源小节、§8.4 加一条自检；H2 侧需新建文件读取通道。**§11 #1 不用改**（仍是逐字节）。

但我给方案 2 判了「结构上无效」，理由是新发现的一条：**反查会让断言退化成恒真式**。H2 读到的是**当前**工程值，于是 `old_url` 恒等于 `episode.url`，`!=` 永远不成立。而 §3.6 想抓的场景恰恰是「H2 基于旧快照、工程期间被人改过」——方案 2 让 H2 直接抄现值，这个场景**永远无法被检测**。投入一条 P0 却拦不住任何东西，比不做更坏，因为团队会以为已有保护。

## 三、我的建议（与你倾向一致，但要多一条子规则）

**方案 1 + 「`non_video_direct_link` 的 `old_url` 允许空串且豁免等值校验」。**

没有这个子规则，方案 1 会在同一处误杀（见上面第 2 条）。加上之后：`invalid_video_link` / `video_unavailable` 走规范化等值，`non_video_direct_link` 只校验格式——因为它压根没有分P形态可对。

补一条你没提但同等重要的：**`normalize_video_url()` 必须 K3 与 K6 共用同一份实现**。K6 的"不下发即校验"也用 `old_url`，两侧各写一份规范化迟早分叉，届时同一条目 K3 说通过、K6 说不过。我把它写进了 §11 #1 的影响面，建议下沉到共享模块。

## 四、文件结构

154 行：索引表 → **OI-01**（缺口 / 4 条证据 / 方案 1 / 方案 2 / 建议 / 对 §11 的影响 4 行表 / 不处理的后果 4 步） → **OI-02**（`status` 三值装不下 `staged`，已结案留档） → 待补登记 2 条。

OI-02 我按你要求写了，但把重心放在**为什么"扩成六值也解决不了"**：缺的是维度不是取值——三值模型没有 `status_updated_by` 与 `evidence_ref`，所以 K3 写"已修复"与 K6 写"已修复"在数据上完全一样，而前者学生打开还是坏的视频。**没有写入者维度，"已修复"就是无法审计的断言。** 这条以后被问到能直接引。

待补登记里另记了两条：`duration_seconds` 与 `old_url` 同源（建议一起裁决，省一轮）、`sample_event_ids` 退化为 `fingerprint` 时语义漂移（T-B1 现状，可接受但需区分计数）。

契约正文我没动，等你跟 K3 侧定完再单独提交。
```

</details>

<details><summary>[2270] 2026-12-01 00:28:47 · USER</summary>

```text
契约正文已改完（`docs/h2_repair_queue_contract.md`，**+58 / −10 行**），`OPEN-ISSUES.md` 171 行已同步。没提交，等你。

## 一、四处正文 + 两处我额外补的

按你那张表执行，另外动了**两处**你没点、但不改会自相矛盾的地方：

| # | 位置 | 改动 |
|---|---|---|
| 1 | 文档头 | 加「修订 2026-12-01」一行（按你给的原话） |
| 2 | §3.1 #12 取值域 | 「规范化后等值」+ 豁免写进取值域（按你的要求，不只写在 §3.6） |
| 3 | §3.6 | 拆成 3.6.1 数据来源 / 3.6.2 八条规则 / 3.6.3 **8 例向量表** / 3.6.4 不一致处理 |
| 4 | §8.4 自检清单 | 第 13 项改写 |
| 5 | §11 #1 | 改什么/为什么/优先级/备注 四格重写（全文见下） |
| **6** | **§10.5 裁决回溯表** | `old_url` 行还写着「逐字节一致」——不改的话，正文说规范化、回溯表说逐字节，**正是我批评契约的那种自相矛盾**。已同步为「规范化后等值 + 豁免」，依据栏注明 2026-12-01 修订 |
| **7** | **§3.6.2 规则 3** | 我初稿写「非 `bilibili.com` 域不做 host 归一」，但 `space.bilibili.com` **就是** `bilibili.com` 子域，措辞自相矛盾（向量表第 8 例会被这条规则绕进去）。已改为「**仅** `bilibili.com`/`m.bilibili.com`/`www.bilibili.com` 三者互为等价，不在三者之列的主机名原样保留」，并显式点名 `space.bilibili.com` 不得被改成 `www.` |

## 二、8 例测试向量表（已写入 §3.6.3）

| # | 输入 | 期望输出 | 考什么 |
|---|---|---|---|
| 1 | `https://www.bilibili.com/video/BV1xx411c7mD/?p=5` | 同左（恒等） | 标准形态 |
| 2 | `https://www.bilibili.com/video/BV1xx411c7mD?p=5` | `…/BV1xx411c7mD/?p=5` | 尾斜杠缺失 |
| 3 | `…/BV1xx411c7mD/?p=05` | `…/BV1xx411c7mD/?p=5` | 前导零 |
| 4 | `http://www.bilibili.com/video/BV1xx411c7mD/?p=5` | `https://…` | `http` |
| 5 | `https://m.bilibili.com/video/BV1xx411c7mD/?p=5` | `https://www.bilibili.com/…` | 移动域 |
| 6 | `…/BV1xx411c7mD/?p=5&t=0` | `…/?p=5` | 丢弃非定位参数 |
| 7 | `…/BV1xx411c7mD/?vd_source=abc&p=5` | `…/?p=5` | 参数顺序无关 |
| 8 | `https://space.bilibili.com/123456789/channel/collectiondetail?sid=998877` | 同左（原样） | 非视频页只归一 scheme/host |

另加两条**判不等**用例（不进表、实现须自测）：bvid 不同、`p=5` vs `p=6`——这是断言真正要拦的错配。

八条规则按序执行：strip → https → 三主机名等价 → 路径 `/video/{BV}/` 补尾斜杠且 BV 段**不 upper()**（避免掩盖上游大小写错误）→ 只留 `p` → `p` 去前导零、缺省 1、非数字视为不等 → 去 fragment → 非 `/video/` 路径只归一 scheme/host。

## 三、§11 #1 改后完整措辞

> **改什么**｜`repair_project()`（`md_repair.py:132-236`）。在 `episode = locations.get(key)`（L175）成功分支之后、`_candidate()` 调用（L191）之前，插入约 **15–20 行**，做三件事：① 实现 `normalize_video_url()`，**逐例通过 §3.6.3 的 8 例向量表**（K3 侧独立实现，不跨仓共享）；② 取 `failure.get("old_url")`，按 §3.1 #12 判断——`reason_code == "non_video_direct_link"` 且值为 `""` 时跳过等值校验，仅校验"是字符串且长度 ≤ 2048"；③ 其余情况两侧都过 `normalize_video_url()` 后做 `!=` 比较（**仍不是** `stable_video_key` 归一化比较）；不一致则构造一条 `manual` 行，`reason` 写"清单 URL 与工程 URL 不一致（url_mismatch），需人工确认"并附**两侧规范化后的值**，`processing_result="needs_manual"`，`continue`，不进 `_candidate`。
>
> **为什么**｜（原文保留）+ 新增：2026-12-01 修订前此处要求"逐字节一致"，但 H2 输入只有 `(bvid,p)`、无 URL 字符串，且同一视频存在 `?p=05`/尾斜杠/`http` 等多种合规写法，逐字节在结构上不可满足（详见 `contracts/OPEN-ISSUES.md` OI-01）。
>
> **优先级**｜P0（对应拍板 3；2026-12-01 修订口径）
>
> **备注**｜① `url_mismatch` 只出现在 K3 输出旁注，不写 H2 的 `reason_code` 列。② **K6 必须用同一张 §3.6.3 向量表独立实现**其"不下发即校验"的比对，两侧不得各写一套——否则同一条目 K3 判通过、K6 判不过。③ 规范化只抹写法差异，不抹 `bvid`/`p`，两条判不等用例必须保持不等。

"附两侧规范化后的值"是我加的：只给"不一致"三个字，人工还得自己跑一遍规范化才知道差在哪。

## 四、OPEN-ISSUES 状态

- 索引表：OI-01 → **「已裁决（方案 1 + 子规则），已落契约 2026-12-01」**
- 新增 §1.5.1「裁决与落地」：6 行落地清单 + 一段说明为什么**不做跨仓共享模块**（K3 在 `md_studio`、K6 在 `02_后端`，共享做不到；且共享模块会被"本地改一行"绕过，向量表不会）——这句是你的理由，我把它写实了
- §1.6 保留原推演并标注「下文为修订前推演，保留以说明过程」
- OI-02 与两条待补（`duration_seconds` 同源、`sample_event_ids` 退化）原样保留

## 五、T-B1 现在会挂一处，已通知 r1-repairqueue

他的 `_old_url_of()` 对**所有**原因码都合成视频 URL。按新契约，`non_video_direct_link` 必须输出 `""`（空串豁免），否则该条合成值与工程合集页值规范化后仍不等 → 100% 被拒。已告诉他改成在 `_finalize()` 里按 `ordered[0]` 判断，并顺带说明：他原来"合成"是风险兜底，现在**合成是契约规定的唯一合法路径**，风险转移到了"该豁免却没豁免"。

可以提交了。
```

</details>

<details><summary>[2278] 2026-12-01 00:29:24 · USER</summary>

```text
三件都做完了。但补退出码时**踩出一个新问题，必须告诉你**：我自己那份证据文件被 gitleaks 扫成了新泄露，基线从 57 涨到 58。

## 1. 退出码（你要的两个值）
```
tmp/m1-gitleaks/gitleaks.exe detect --source . --log-opts=--all --report-format json -r tmp/g.json; echo "EXIT=$?"
EXIT=0
python -c "import json;print('COUNT=',len(json.load(open('tmp/g.json'))))"
COUNT= 0
```
（72 commits / 123.70 MB，`no leaks found`）

**顺带发现卡里的 V1 命令本身有坑**：`-r /tmp/g.json` 在 Windows 上不行。
- `gitleaks.exe` 收到 `/tmp/g.json` 被 MSYS 转成 `C:\Users\hong2\AppData\Local\Temp\g.json`
- 但 Windows 版 python 把 `/tmp/g.json` 解析成 `C:\tmp\g.json` → `FileNotFoundError`
- 即写和读落在两个地方。**V1 请改成相对路径 `-r tmp/g.json` 配 `open('tmp/g.json')`**，别用 `/tmp/`。

## 2. 新问题：我把自己扫中了（基线 57 → 58）
你已经提交了 `8787567 R1(T-F1): gitleaks 基线 57 条…`，这个提交把我那份 `gitleaks-before.txt` 一起提进去了，而里面有一句我写的原文：
```
这 3 条的 `Match` 均为 `content_key": "c.md_[REDACTED]"`（与已有 54 条同一假值）
```
→ 被 `generic-api-key` 判为新泄露 1 条：
```
8787567c...:docs/evidence/SC-01/gitleaks-before.txt:generic-api-key:125
```
测出来：72 commits 扫出 **1 条**，落点就是我自己的证据文件。

处置（已做）：
- `gitleaks-before.txt` 里两处字面假值全部脱敏成 `c.md****`（工作区已改，`grep` 字面值为 0）
- 第 58 行记入基线：`8787567c...:docs/evidence/SC-01/gitleaks-before.txt:generic-api-key:125`
- `gitleaks-after.txt` 里补了「58 行怎么来的」对照表（54 + 3 + 1）

现状：`EXIT=0 / COUNT=0 / .gitleaksignore=58 行 / staging.env 命中=0`。

**一个建议**：`8787567` 是你几分钟前刚提的、大概率没推。如果 amend 成脱敏版，那第 58 行就能删掉、行数回到 57，门禁照样 0。不 amend 也完全没问题，多一行彻底无害。你定，我不动 git。

## 3. 补的证据说明（按你给的原文）
`gitleaks-before.txt` 附二 和 `gitleaks-after.txt` 都加了，一字未改：
> 第 55–57 行来自 `788b3ea`（2026-12-01 00:12，`dev/muse-fix-duration-20261129` 分支，本文件编写前 13 分钟新增）。若该分支日后被 rebase / 删除，这 3 行会成为无效条目，可同步删掉，不影响其余 54 条。

## 4. 待你提交（我没做任何 git 写操作）
```
 M .gitleaksignore
 M docs/evidence/SC-01/gitleaks-after.txt
 M docs/evidence/SC-01/gitleaks-before.txt
```
其余 `??` 是别的 agent 的，不是我的。

## 5. 给你一条教训（建议一起写进 PIT-011）
**证据文件本身也会被扫。** 写证据时引用命中值必须当场脱敏（`前4位 + ****`），不能为了"可读"把原文抄进 md——我这次就是抄了原文，导致自己的提交把门禁又顶红一条。这和 PIT-011 第一条判据「值必须脱敏」是同一个道理，只是换了个位置发生。
```

</details>

<details><summary>[2290] 2026-12-01 00:35:20 · USER</summary>

```text
三处已改完，真 fixture 已进仓库。默认不再截断。

## 1. `max_groups` 默认改 `None`

`DEFAULT_MAX_GROUPS: int | None = None`。参数保留，谁要截断谁显式传。理由照你说的：契约 §2.1 只限 `items ≤ 500 条/批`，没有组数上限；27 组 × 平均 8 条远不到 500。文件头也写清了"早期任务卡的 10 组上限来源存疑，已废弃"。

## 2. 真 fixture 已覆盖

`02_后端/homework_web/fixtures/h2_error_fixture.json` ← 黄恩琪那份，136,044 B / 234 events / 27 组。
CLI 的 `_load_sample` 本来就能吃 `{schema_version, generated_at, note, active_students_by_version, events[]}` 这层壳（取 `data["events"]`），不用改调用方式。
我自造的那份已丢弃。

## 3. 两条真 fixture 测试（不是自造数据）

- `test_real_fixture_default_mode_keeps_all_27_groups`：断言 `len(events)==234`、`count_groups==27`、默认 `build_repair_queue(events)` 出 27 条、三元组唯一、每条 15 键、`group_id` 逐条等于 `VID-{aid}-{bvid}-p{p}`
- `test_real_fixture_explicit_cap_must_warn_not_silent`（`caplog`）：`max_groups=10` → 10 条，且 `caplog.text` 必须含 `TRUNCATED` / `kept 10 of 27 groups` / `dropped 17`

另外把原来那条"默认 10"的用例反过来了：`test_default_does_not_truncate_and_cap_is_opt_in` 现在断言默认出 13 条、显式 10 时才截断且带告警。

## 4. 告警（stderr，logger 走 logging.WARNING）

三类，都不静默：

```
WARNING TRUNCATED: kept 10 of 27 groups, dropped 17 groups (max_groups=10；契约无组数上限，被丢的组永远不会被修复)
```
```
WARNING OLD_URL_SYNTHESIZED: 27 of 27 items 无 payload url 原值，已按标准分 P 形态兜底: VID-ASSIGN-DEMO-001-BV1ZZZZZZZZZ-p17, ... — 合成值可能与工程 episode.url 差一个字符，下游 P0 断言会判 url_mismatch
```
```
WARNING SKIPPED_EVENTS: 183 条事件未进入清单 {'non_video': 170, 'invalid_key': 12, 'invalid_reason': 1, 'no_timestamp': 0}
```
```
WARNING COURSE_MISMATCH: items 跨 3 个课程 [...]，顶层 course='算法入门（造数据）' — 契约要求条目 course 与顶层一致，按课程分文件投递
```

顺带采纳了 r1-contracts 的两条提醒，都做成**告警而不是新字段**（§3.4 禁止未登记字段，所以一个字节都没往条目里塞）：
- 合成 `old_url` 会逐条点名（最多 5 个 `group_id` + 总数）
- `dedup_key` 缺失退化到 `fingerprint` 的语义（拿到的是异常簇而非单条）我只在代码注释里写明，没有改行为

## 5. 原始输出
```

</details>

<details><summary>[2297] 2026-12-01 00:36:53 · USER</summary>

```text
OI-03 已写入 `docs/contracts/OPEN-ISSUES.md`，**OI-03 本节 66 行**，文件总 234 行（原 171 + 63）。索引表已加一行。契约正文未动（`git diff --name-only` 里没有 `h2_repair_queue_contract.md`）。

我没有只抄你那三条，而是拿 fixture 实算了一遍，**补出两条你没点的偏差**，其中一条比你给的三条都严重。

## 一、我补的两条

**偏差 1（我补，最严重）：`payload` 用的键是 `reason_code`，契约规定是 `failure_reason`——64/64 条全命中。**

不是个别笔误，是**全部 64 条视频事件**都写成了 `payload.reason_code`。你现在看到的"51 条正常出队"之所以成立，纯粹因为 T-B1 写了读侧 fallback（`failure_reason` → `reason_code` → `reason`）。

**这是整份报告里最该先修的一条**：偏差 2/3 各影响 1–12 条，这条影响 64 条全部。它现在没暴露是因为消费方容错；哪天消费方按契约严格只读 `failure_reason`，**所有条目都会拿不到原因码**，而且是静默的（`_parse_event` 不校验 payload 内部键）。我把它的优先级排在处置表第 3 位并标注"必改项，不是风格问题"。

**偏差 5（我补）：`assignment_id` 与 `course` 不是 1:1。**

`ASSIGN-DEMO-001` 同时出现在算法入门和视觉学习，`002`/`003` 三门课都出现。契约是「一课程一文件」，于是按课程拆文件后"全局唯一"退化为"**文件内唯一**"——实测确实有 1 例跨课程重复三元组：`ASSIGN-DEMO-002 / BV1ZZZZZZZZZ / p=9` 同时在算法入门与视觉学习。不是契约漏洞（真实场景一个作业只属一门课），但要知道：将来真出现跨课程作业，H2 按 `(assignment_id,bvid,p)` 全局聚合与按文件聚合会**给出不同答案**，`affected_students` 会重复计。T-B1 的 `--course` 过滤已兜住，不用她改。

## 二、你问的"12 条属于哪些组、是否少算人数"——答案是更坏的形态

我按 `(assignment_id, course, p)` 回查了：

| 课程 | 视频事件 | 坏 bvid | 坏 reason | 有效 |
|---|---|---|---|---|
| 算法入门 | 19 | 1 | 0 | 18 |
| 英语精读 | 12 | **8** | 0 | **4** |
| 视觉学习第一期 | 33 | 3 | 1 | 29 |
| 合计 | 64 | 12 | 1 | **51**（27 个问题组） |

**13 条被挡的里，12 条是"整组丢失"，只有 1 组是"少算 1 人"。** 整组丢失意味着该组没有任何其他有效上报 → 问题组直接消失，**下游零痕迹**（不进清单，也不进拒收报告）。

最坏的一组：`ASSIGN-DEMO-003 / 英语精读 / p=8` 有 **6 条**坏 bvid，全被挡 → 本该 `affected_students=6` 的组彻底不存在。

叠加后果：**英语精读 12 条事件里 8 条作废（67%）**，按课程导出时这门课几乎空掉——排障的人会得出"英语精读没问题"的结论，实际是数据被挡光了。

我把这写成一句与 OI-01 同构的判断：**静默丢弃比报错危险**。建议 H2 丢弃时至少 log「本批 N 条因 bvid 非法被丢弃，涉及 M 个组」，否则谁都不知道少了什么。这条已进处置表第 6 项。

## 三、偏差 3 我补了两个细节

- 具体定位：`ASSIGN-DEMO-002 / 视觉学习 / BV1ZZZZZZZZZ / p=9`，学生 `造数据S003`，`dedup_key=dedup-sc34-0233`。
- **更有意思的是**：同一三元组的另一条上报出现在**算法入门**课，原因是 `video_unavailable`（合法）。也就是说同一个视频，在算法入门的文件里合法、在视觉学习的文件里非法——**一个文件整批失败，另一个正常出**。这正是偏差 5 的连带后果，排障时极易误判成"视觉学习的 H2 导出坏了"。

## 四、章节结构（66 行）

3.1 五处偏差表 → 3.2 偏差 2 的实际影响（含课程分布表 + 整组蒸发的分析）→ 3.3 偏差 3 为何单独提（整份拒收 + 报错无行号 + 上述双课程细节）→ 3.4 与「一课程一文件」的关系（含跨课程三元组 1 例）→ 3.5 建议处置 6 项（你那 4 项 + 我补的"改键名"与"丢弃计数日志"）。

## 五、待你决定一件事

偏差 1（键名 `reason_code` → `failure_reason`）到底算谁的活：是让黄恩琪重出 fixture，还是**承认契约该改**（把 `failure_reason` 放宽为"`failure_reason` 或 `reason_code` 二者之一"）？

我倾向**让她改**，理由是契约 §3 的 `failure_reason` 已被 §4 三值白名单、K3、K6 四方引用，放宽等于让每个消费方都写两份取值逻辑；而 fixture 改一个键名是 1 分钟的事。但这是你的判断，我没写进 OI-03 的裁决，只标了"必改项"。
```

</details>

<details><summary>[2304] 2026-12-01 00:38:06 · USER</summary>

```text
OI-03 已按你的三条要求改完。**文件 257 行，OI-03 本节 86 行**。只动了 `docs/contracts/OPEN-ISSUES.md`，契约正文没碰。

## 一、处置表 7 项按严重度排序（最终版）

| # | 严重度 | 对象 | 动作 |
|---|---|---|---|
| 1 | **最高**（64/64） | 黄恩琪 | `payload.reason_code` → `failure_reason`（必改项） |
| 2 | **高**（12 个组消失） | 黄恩琪 | 修正 `BV1XXXXXXXX` 9 位占位符 |
| 3 | 中（1 条但**整份拒收**） | 黄恩琪 | 确认 `unexpected_new_code` 是负例还是笔误 |
| 4 | 中（观测机制） | T-B1 | fallback 保留 + 计数警告 `KEY_FALLBACK: 64/64 items ...` |
| 5 | 低（防误读） | 黄恩琪 | fixture `note` 写清「64 视频（51 有效）+ 170 崩溃」 |
| 6 | 低（长期） | H2 导出 | 自检加白名单 + bvid 正则，投递前拦 |
| 7 | 低（长期） | H2 导出 | 丢弃时打计数日志（条数 + 组数） |

关于位置：你原说 KEY_FALLBACK 列**第 7 项**，但你后面又要求按严重度排、且明确第 2 位是"12 条整组消失"。我按**后一条**执行，把它放到第 4，并在表下写了一句编号说明——它虽不修数据，但决定第 1 项**是否已被修好**，所以排在三个数据问题之后、四条杂项之前。若你仍要它回第 7，一句话我调。

`KEY_FALLBACK` 的判据按你的原话写进去了：**警告出现即表示上游未改**，作用是**自清除**——黄恩琪改完 fixture 警告自然消失，谁都不用记着回来删代码。我补了一句为什么它必须进处置表：否则"消费方容错掩盖契约违反"这件事只存在于今晚的对话里，下一个接手的人无从知道。

## 二、新增 §3.6 裁决段（记录"不放宽契约"）

按你的思路写成 A/B 对比表 + 否决理由：

- **否决 B（放宽为二者之一）的核心**：`failure_reason` 被**四处**引用（契约 §4 白名单、K3 `md_repair.py:154`、K6 下发校验、H2 导出自检），放宽 = **四个消费方各写一份双键取值逻辑**，四份迟早分叉，**且不报错**。
- 我把它接到了本轮主线：这不是新问题，和"两套 telemetry、两个 insights、两个 on-deny 口径"是同一个病。
- 结尾一句代价对比：改键名 1 分钟；放宽 = 给未来埋第四个分叉点，**且这个分叉点永远不会自己暴露**。

索引表状态已改为「**已裁决：改 fixture、契约不放宽（2026-12-01）**；待黄恩琪修正」。

## 三、偏差 5 的时态已写明

按你给的措辞写进去，并加了一句防误读：

> 这是**造数据的产物**，不是契约缺陷。真实 H2 数据里一个 `assignment_id` 只属一门课。记录此条的目的是留一个时态判断：将来若**真出现跨课程作业**，按 `(assignment_id,bvid,p)` 全局聚合与按文件聚合会给出不同答案、`affected_students` 重复计，**到那时才需要升 v2 引入 `course_id`**。

补的那句是："下一个人看到'同一三元组跨两个课程文件'很容易判成'契约有漏洞，去改契约'——那是把造数据的瑕疵当成规范缺陷。当前契约无缺陷，只有 fixture 不真实。"

## 四、"静默丢弃比报错危险"已提到结论位

不再是备注，改成 3.2 结尾的独立引用块，并加了一句把两条 OI 串起来：

> **OI-01 是"要求做不到 → 假装做到"（编 URL），OI-03 是"数据不合法 → 悄悄丢掉"。两者都让下游看到一个看起来正常的结果。**

数字也按你的口径校准了：**12 条坏 bvid 里 11 条整组消失、1 条少算 1 人**；加上那条非法 `reason_code` 也整组消失 → **13 条被挡、合计 12 个问题组彻底不存在**。

## 五、一处我自己的失误，说明一下

上一版追加 OI-03 时，我把 `## 待补登记（占位，发现即补）` 这行**小节标题吃掉**了（替换锚点包含它），导致两条占位条目变成悬空列表。本次已恢复，现在结构是 3.1→3.6 六节 + 待补登记，`grep "^## "` 核对过：OI-01 / OI-02 / OI-03 / 待补登记 四节齐全。如果我上一版报给你的内容已被你提交，这次提交会带上这个修复。
```

</details>

<details><summary>[2314] 2026-12-01 00:40:23 · USER</summary>

```text
四件全部做完。1–3 在上一条已落地（你那条消息应是与我的回报交叉了），第 4 件刚做完。

## 1. fixture 已换真包
`02_后端/homework_web/fixtures/h2_error_fixture.json` = 黄恩琪那份，136,044 B / 234 事件 / 27 组。CLI 吃 `{"events": [...]}` 外层（`_load_sample` 取 `data["events"]`），不用改调用。我自造的已丢弃。

## 2. `max_groups` 默认 `None`
`DEFAULT_MAX_GROUPS: int | None = None`。参数保留，显式传才截。

## 3. 显式截断告警（stdout + stderr 双份，措辞对齐你给的原文）
```
TRUNCATED: exported 10 of 27 groups, dropped 17
WARNING TRUNCATED: kept 10 of 27 groups, dropped 17 groups (max_groups=10；契约无组数上限，被丢的组永远不会被修复)
```

## 4. `non_video_direct_link` → `old_url = ""`（新做的）
- 按**主因**判断（`ordered[0]`），不是"reasons 里含非视频"；主因 `video_unavailable` + 附加 `non_video_direct_link` 仍合成
- 该类条目 `duration_seconds` 同时强制 `0`
- 显式给了 `old_url` 时仍优先（契约 §3.6.1 允许 H2 提供原值，只是禁止反查工程文件）；显式给的是合集页时**原样保留**，不被规范化改写成视频域名
- 顺带按 §3.6.2 把 `old_url` 从"逐字节透传"改成八条**规范化**：`https` / `www.bilibili.com` / `/{BV}/` / `p` 不补零 / 丢 `t`·`vd_source` / 去尾斜杠 / BV 大小写保持

## 原始输出
```

</details>

<details><summary>[2330] 2026-12-01 00:42:27 · USER</summary>

```text
两件都改完，测试 23 例全过。

## 1. `--course` 改成过滤器 + 多课程拒绝导出

- `--course=<名称>` → **过滤事件**，只留该课程，顶层 `course` 自然等于它（不再是"贴标签"）
- 不带 `--course` 且检出 >1 个课程 → **exit 2，不落盘**
- 指定了不存在的课程 → exit 2 + `ERROR COURSE_EMPTY`

```
$ python -m dashboard.repair_queue --sample=fixtures/h2_error_fixture.json --out=<tmp>/mix.json
EXIT=2

ERROR COURSE_MIXED: items 跨 3 个课程 ['算法入门（造数据）', '英语精读（造数据）', '视觉学习第一期（造数据）']
      契约要求单文件单课程（§3.1 #3）。请用 --course=<名称> 逐个导出，或按课程拆分 H2 输入。
```
`out` 文件未生成（测试里断言了 `not out.exists()`）。

## 2. 三个课程分别导出

```
=== 算法入门 ===
events=19
groups_total=12
groups_exported=12
顶层 course = 算法入门（造数据），items 课程集合 = {'算法入门（造数据）'}

=== 英语精读 ===
events=12
groups_total=4
groups_exported=4
顶层 course = 英语精读（造数据），items 课程集合 = {'英语精读（造数据）'}

=== 视觉学习第一期 ===
events=33
groups_total=11
groups_exported=11
顶层 course = 视觉学习第一期（造数据）
```
**12 + 4 + 11 = 27**，与不分组时的总数一致，没有组在过滤中丢/重复。

## 3. `KEY_FALLBACK` 计数告警（新增，自清除）

保留 fallback，按"事件"计（不是按条目），所以 64 条视频事件全算：

```
=== 算法入门 === WARNING KEY_FALLBACK: 19/19 条视频事件使用 payload.reason_code（契约键为 failure_reason），请上游修正
=== 英语精读 === WARNING KEY_FALLBACK: 12/12 条视频事件使用 payload.reason_code（契约键为 failure_reason），请上游修正
=== 视觉学习第一期 === WARNING KEY_FALLBACK: 33/33 条视频事件使用 payload.reason_code（契约键为 failure_reason），请上游修正
```
全量跑（不分课程）时是 **`19+12+33 = 64/64`**，测试里直接断言了 `"KEY_FALLBACK: 64/64" in caplog.text`。
黄恩琪把键改成 `failure_reason` 后这条自然消失，不需要谁回来删代码。

## 4. `SKIPPED_EVENTS` 前推一步：补了"整组消失"组数

```
WARNING SKIPPED_EVENTS: 8 条事件未进入清单 {'non_video': 0, 'invalid_key': 8, 'invalid_reason': 0, 'no_timestamp': 0}；其中 invalid_key 涉及 3 个组整组消失（该组无其他有效上报）
```
英语精读正好印证你说的坑：12 条事件里 8 条作废，输出只剩 4 个组，**但告警第一行就写了"3 个组整组消失"**，排障不会误以为"英语精读没问题"。

按 `(assignment_id, p)` 在该课程子集内粗算，成本 O(n)。与你说的 11 组口径有差异，原因：我排除了 `invalid_reason` 那一类（只统计 `invalid_key`），且按课程子集统计（跨课程同 `(aid,p)` 不算重复丢）。全量口径下实际是 6 个 `invalid_key` 组消失 + 1 个 `invalid_reason` 组消失。措辞里写的是"其中 invalid_key 涉及 N 个"，与统计口径一致。

## 5. 测试

```
$ python -m pytest dashboard/tests_repair_queue.py -q
.......................                                                  [100%]
23 passed in 0.91s
EXIT=0
```
新增 5 例：`KEY_FALLBACK 64/64`、单条 fallback 计数、`COURSE_MIXED` exit 2 且不落盘、`--course` 过滤后单课程且 4 组、未知课程 `COURSE_EMPTY`。

一个环境细节：原来用 `tmp_path` 时，pytest 退出清理系统 Temp 目录会被沙箱拦成 `PermissionError`（测试本身是过的，但退出码不干净）。我把 CLI 测试改成写仓库内 `dashboard/_tb1_sandbox/`，模块级 fixture 收尾删除，现在验收原命令 `python -m pytest dashboard/tests_repair_queue.py -q` 退出码 0、目录也清理干净。

`group_id` 规则、"不设 other 桶"、15 字段、`non_video → old_url=""` 全部未动。
```

</details>

<details><summary>[2344] 2026-12-01 00:43:26 · USER</summary>

```text
这三项在上一轮已经全部落地（我们的消息又交叉了），我原样复跑一遍给你四个数。测试 **23 例全过，EXIT=0**。

## 1. 不带 `--course` 跑真 fixture

```
$ python -m dashboard.repair_queue --sample=fixtures/h2_error_fixture.json --out=<tmp>/mix.json
EXIT=2
```
```
ERROR COURSE_MIXED: items 跨 3 个课程 ['算法入门（造数据）', '英语精读（造数据）', '视觉学习第一期（造数据）']
      契约要求单文件单课程（§3.1 #3）。请用 --course=<名称> 逐个导出，或按课程拆分 H2 输入。
```
`out` 文件**没有生成**（测试断言 `not out.exists()`）。不是"告警后照导"。

## 2. 三个课程分别 `--course` 跑

| 课程 | events | 组数 | 顶层 course | items 内课程集合 |
|---|---|---|---|---|
| 算法入门（造数据） | 19 | **12** | 算法入门（造数据） | 仅该课程 |
| 英语精读（造数据） | 12 | **4** | 英语精读（造数据） | 仅该课程 |
| 视觉学习第一期（造数据） | 33 | **11** | 视觉学习第一期（造数据） | 仅该课程 |

**12 + 4 + 11 = 27 = 不分课程时的总组数**，过滤过程没有丢组也没有重复计数。

和你预估的 9/2/16 不同，差异原因查清了：分组键是 `(assignment_id, bvid, p)`（契约 §5.1），不是 `(assignment_id, course, p)`。全库只有 1 个三元组跨课程（`ASSIGN-DEMO-002 / BV1ZZZZZZZZZ / p=9`，同时出现在算法入门与视觉学习），而这两条恰好都是 `unexpected_new_code` 非法码、本来就被挡掉，所以过滤前后总数都是 27，不会因为跨课程而多出一组。你那个 9/2/16 应该是按 `(aid, course, p)` 或别的口径估的。

## 3. `KEY_FALLBACK` 告警原文

```
WARNING KEY_FALLBACK: 64/64 条视频事件使用 payload.reason_code（契约键为 failure_reason），请上游修正
```
按**事件**计（不是按条目），所以是 64 而不是 51。分课程跑时分别 19/19、12/12、33/33，恒等于各自视频事件数。fallback 保留、警告自清除。

## 4. 测试数

```
$ python -m pytest dashboard/tests_repair_queue.py -q
.......................                                                  [100%]
23 passed in 1.57s
EXIT=0
```

## 附：第 3 项（整组消失）也做了，顺便更正一个数

```
WARNING SKIPPED_EVENTS: 183 条事件未进入清单 {'non_video': 170, 'invalid_key': 12, 'invalid_reason': 1, 'no_timestamp': 0}；其中 invalid_key 涉及 5 个组整组消失（该组无其他有效上报）
```
**全量口径是 5 组**（我上一条回报里写的 6 是"三个课程分别统计后相加"，同一组跨课程时会被重复计一次，已改用全量口径为准）。英语精读那次的告警是 `8 条事件…涉及 3 个组整组消失`，能让"12 条只剩 4 组"这件事留下痕迹而不是看起来正常。

R1 这条卡我这边收尾：三个产出（`repair_queue.py` 468 行 / `tests_repair_queue.py` 23 例 / 真 fixture 234 事件）已齐，未动 `urls.py` / `settings.py` / `selectors.py` / 迁移，无 git 写操作。
```

</details>

<details><summary>[2349] 2026-12-01 00:43:43 · USER</summary>

```text
[Framework Auto-Notification]
Teammate "r1-contracts" failed.
Task: r1-contracts
Duration: 42s
Error: 429 您的使用量已超出频率限制，将在 2026-12-01 21:35:36 UTC+8 重置，您也可以切换其他模型继续使用。 (01a22d5730d27bc2b26a487247654933/01a22d3a-ea32-7663-929c-5600e2823b9d)
```

</details>

<details><summary>[2351] 2026-12-01 00:44:05 · USER</summary>

```text
[Framework Auto-Notification]
Teammate "r1-bootstrap" failed.
Task: T-E1 依赖锁定与bootstrap
Duration: 31m 3s
Error: 429 您的使用量已超出频率限制，将在 2026-12-01 21:35:36 UTC+8 重置，您也可以切换其他模型继续使用。 (01a22d5789447831b8f60378268ccdd9/01a22d3b-1b3d-7cc5-81a6-aead35334205)
```

</details>

<details><summary>[2353] 2026-12-01 00:44:20 · USER</summary>

```text
继续推进
```

</details>

<details><summary>[2354] 2026-12-01 00:45:15 · USER</summary>

```text
<conversation_history_summary>
Summary:

1. **Primary Request and Intent:**

   用户的核心意图按时间线如下：

   - 起初要求把 2026-11-25 的会话内容归档到个人 AI 知识库，包括 baseline sha 踩坑、按时率接口口径、服务器 DB 排查、论文交接包位置、黄恩琪 8 问状态等。
   - 随后要求判断任务重新分配是否合理：读取 PDF 项目任务书和四人单独任务书，判断 2026-11-25 的任务重分配。
   - 要求根据个人任务书补充成完整分配，并生成洪铭浩本人任务书。
   - 要求用《长春理工大学应用光学课程_P001-P004_逐视频作业》MD 实测 0.12.1 导入链路。
   - 要求读取线上团队知识库、学习六份任务书、汇总四份交接包、批复廖一涵 5 个问题。
   - 明确改口径：
     - “上报可以带学校姓名等，方便定位问题，机器标识也要带上”，推翻此前“不带姓名学校”的批复。
     - “不算做合入的，就算做独立开发情况”。
     - “就是根据任务书的独立开发情况”。
   - 后续要求根据 PDF《项目说明与改进任务书》量化整体完成进度。
   - 明确纠正归属口径：
     - “任务pdf是总体任务书，相关的任务分配以md个人分配为主”。
   - 补充廖一涵新交接包，指出线上知识库也上传了东西。
   - 多次要求收尾、停止、继续工作：
     - “完成一半先收尾吧，我要转场了”
     - “先收尾吧”
     - “没有完全停下来”
     - “继续工作”
   - 明确要求自己全干：
     - “我的意思是我要全部干了，根据现在的汇总，然后用出方案，目标不变”
   - 要求利用本地 AI 知识库：
     - “我本地也有ai知识库也可以读一读，什么东西都有”
   - 要求验收标准按最高标准：
     - “验收水平照最高来写”
   - 明确第一步不是合并，而是交叉核验串联：
     - “首先现在第一步我觉得是交叉对比分析核验，把分开做的东西串联到一起，我本地有服务器内网密钥和相关的所需所有东西，”
   - 明确实际执行者应是 WorkBuddy/AI：
     - “就是反正是workbuddy干，你可以先搜集你所需的资料什么的，自己看着办，然后出一套方案”
     - “因为每个人独立做接口很乱要贯穿统一嘛”
     - “傻瓜，先读读ai知识库，我们是可以不依赖别人独立开发的”
     - “写一套ai干的方案啊”
   - 最终要求全量推进并多 agent 并行：
     - “你开始全量推进”
     - “多agent跑”
     - “继续推进”
   - 当前最新请求是生成本次对话的详细结构化总结。

2. **Key Technical Concepts:**

   * **PDF 总体任务书 vs MD 个人任务书**
     - PDF 是验收标准来源（SC-01~SC-45 的编号化验收条目）。
     - MD 个人任务书是归属和范围来源。
     - 两处曾严重冲突：PDF 把 SC-08 放洪铭浩、SC-23 放冯思语；MD 实际分别归冯思语、黄恩琪。

   * **独立开发完成度 vs 合并/核查完成度**
     - 用户明确要求“不算合入，只算独立开发情况”。
     - 后续又要求按 PDF 全功能目标推进，验收按最高标准。

   * **最高验收标准**
     - PASS 需要五要素：命令可复现、原始输出、代码定位、见证物、复核人＋日期。
     - AI 自述、截图、自证不能充当外部复核。
     - 单人执行时，隔离上下文 agent、虚拟机、脚本化复算可作为“隔离见证”。

   * **代码三态**
     - `b12cb5f`：基线。
     - `ab906f3`：`main` 发布态。
     - `ddbcbe2`：开发态 HEAD，本期 19 个提交都在这里。
     - 实测 `main` 是 `ddbcbe2` 的祖先，`git merge --ff-only ddbcbe2` 可零冲突快进。

   * **多 agent 执行架构**
     - 方案 D 定义六轨：A telemetry，B dashboard/指标，C 客户端回传，D UI，E 工具/CI，F 门禁文档。
     - 核心纪律：agent 不改自己的判据；主控独占 git 合并和四个红级文件：`urls.py`、`settings.py`、`web_

> …（本条原文共 21216 字符，为 08:05 上下文压缩摘要，全文见 `docs/handover/20261201-conversation-full.md` 对应时间戳与 `-raw.jsonl`）…
```

</details>

<details><summary>[2355] 2026-12-01 00:45:16 · USER</summary>

```text
Please continue with the conversation based on the summarized context above. Maintain the same level of detail and helpfulness as before the summarization.
```

</details>

<details><summary>[2560] 2026-12-01 01:06:12 · USER</summary>

```text
T-B2 · SC-23 真收口 已完成。全程未执行任何 git 写操作，未切分支，未碰红级文件。

【改动文件清单】（4 个，均在授权白名单内）
1. 源码工作区/v0714-independent-20261024/02_后端/homework_web/dashboard/analytics.py（已跟踪，M）
   - 删掉 `from accounts.models import Profile`，导入改为 `from . import audience, logical_assignment, selectors`（22 行）
   - 原 92-95 行私有 `Profile.objects.filter(role=STUDENT, user__is_active=True).values(...)` 删除，改为 93-100 行 `for item in selectors.active_students()`，仅做 Profile→dict(user_id, school_name, student_name) 适配
2. 源码工作区/v0714-independent-20261024/02_后端/homework_web/dashboard/reports.py（已跟踪，M）
   - 删掉 `from accounts.models import Profile`，`from . import audience, selectors`
   - `_active_profiles()` 原 150-159 行私有过滤删除，改为 150-155 行 `for item in selectors.active_students()`，沿用 `_clean()` 与空姓名过滤
3. 源码工作区/v0714-independent-20261024/02_后端/homework_web/dashboard/tests_sc23_active_students.py（新增，??）— 4 个测试
4. docs/evidence/SC-23/audit.md（新增，??）— 旧写法/新调用点表 + 分母口径唯一实现 + 四场景审计行 + 验收原始输出

未改 selectors.py / audience.py 的函数语义；未重构 completion_rate；没有复制第三份过滤逻辑（V1=0）。

【验收命令原文与实际输出】工作目录：源码工作区/v0714-independent-20261024/02_后端/homework_web

V1 原文：`grep -rn "Profile.objects.filter(role=Profile.Role.STUDENT" dashboard/analytics.py dashboard/reports.py | wc -l`
输出：`0`（期望 0，通过）

V2 原文：`grep -rn "active_students" dashboard/analytics.py dashboard/reports.py | wc -l`
输出：`4`（期望 ≥2，通过）。明细：
dashboard/analytics.py:91:    # SC-23：学生分母口径唯一实现见 selectors.active_students()，此处只做
dashboard/analytics.py:99:        for item in selectors.active_students()
dashboard/reports.py:150:    # SC-23：学生分母口径唯一实现见 selectors.active_students()，此处只把
dashboard/reports.py:154:        for item in selectors.active_students()

V3 原文（任务卡命令 + CI 必需环境变量 + 仓库 venv 解释器）：
`DJANGO_SECRET_KEY="ci-test-only-dummy-secret-key-not-for-production-0123456789abcdef0123456789" DJANGO_DEBUG="false" /d/Dev/StudyCheck/.venv-studycheck/Scripts/python.exe manage.py test dashboard.tests_sc23_active_students -v 1`
输出：
Found 4 test(s).
System check identified no issues (0 silenced).
Creating test database for alias 'default'...
....
----------------------------------------------------------------------
Ran 4 tests in 1.324s

OK
Destroying test database for alias 'default'...
（首轮 1.544s、复跑 1.324s，两轮均 OK）
说明：settings.py:23-24 在 DEBUG=False 且用默认 insecure key 时拒绝启动；.github/workflows/ci.yml:38-39 同样注入这两个变量，故沿用 CI 测试专用值。裸 `python manage.py test ...` 不做此设置会因 ImproperlyConfigured 失败，非代码问题。

V4 原文：`grep -c "PASS |" docs/evidence/SC-23/audit.md`
输出：`4`（四个场景各一行：inactive 学生 / 非学生角色 / 空学校 / 同名不同校）

【测试通过数】4/4 通过，失败数 0（Found 4 test(s) … OK）。

【REQ】无。不需要改任何红级文件。

【未达成红灯】无。V1–V4 全绿。

【需主控知悉的两点】
1. audience.py:43 仍保留历史平行 `active_students()` 定义（与 selectors 的过滤条件相同），按本卡禁改「其他 dashboard 业务文件」未触碰；本次统一的是 analytics/reports 两个真实调用点，分母唯一实现明确为 selectors.active_students()，审计表已如实写明。若主控希望连 audience 也收编，需另开卡授权。
2. docs/evidence/SC-23/ 目录原先不存在，我新建了该目录再写 audit.md；这是产出路径本身，不属于越界改文件。
```

</details>

<details><summary>[2573] 2026-12-01 01:07:29 · USER</summary>

```text
T-B4 路径确认：任务卡产出写 `02_后端/docs/metrics.md`，验收 V2 命令是 `grep -c "..." 02_后端/docs/metrics.md`（似从仓库根执行）。但仓库根没有 `02_后端/`，实际后端代码在 `源码工作区/v0714-independent-20261024/02_后端/`（T-B2 的 dashboard/analytics.py、T-B3 的 receiver/timer_store.py 都落在此处；T-B2 的证据落根 `docs/evidence/SC-23/`）。请确认 metrics.md 应写到哪个路径：
A) `源码工作区/v0714-independent-20261024/02_后端/docs/metrics.md`（与后端源码同树，我倾向此项）
B) 仓库根新建 `02_后端/docs/metrics.md`（让 V2 原样 grep 命中）
我按你确认的路径落盘，`docs/evidence/SC-31/metrics-crosscheck.md` 明确落仓库根。内容撰写先并行推进。
```

</details>

<details><summary>[2592] 2026-12-01 01:09:05 · USER</summary>

```text
已读完 T-E2E3E4 任务卡与必读材料。开始实施前确认一处路径口径（影响 V1–V3 机器判）：

仓库里 `tools/verify/check_episode_md.py` 只存在于 `源码工作区/v0714-independent-20261024/tools/verify/`（340 行，与 05_黄君御.md 描述完全一致）；仓根没有 `tools/` 与 `skills/`。05_黄君御.md:127 把「主干」指为 v0714 目录，但任务卡产出写的是 `skills/...`、`tools/verify/...`，且 CI 同时探测仓根与 v0714 两处。

我的默认方案（已按此推进，若与你口径不符请立刻纠正，文件移动无需 git 写操作）：
- skill 唯一副本落 `源码工作区/v0714-independent-20261024/skills/video-study-md-builder/`（与 V2/V3 的 `python tools/verify/...` 同一工作根，也满足 SC-42「并入主干」的审计口径）；
- 修改 v0714 现有 `tools/verify/check_episode_md.py`；
- `.github/workflows/ci.yml`、`docs/evidence/SC-41|SC-42/` 落仓根（这两个路径仓根已存在）。
- 另：两份 skill 实体（打包交付区两个目录 + 论文板块 zip + 课程资料 zip）逐字节完全相同，本地 AI 知识库检索不可用（ima/tencent_docs/tencent_drive/tencent_meeting 均 exchange_failed），按「两份合一份」合并后会在证据中说明。

如你希望 skill 落仓根 `skills/`，回一句我就改落点。
```

</details>

<details><summary>[2607] 2026-12-01 01:10:36 · USER</summary>

```text
T-A1A2 · telemetry 合一已完成。严格按任务卡执行，以洪版为底座，只并廖版 correlation_id / FeedbackTicket / FeedbackStatusLog / 8 类枚举 / 状态流转；未并廖版 migrations/0001；全程无 git 写操作、未切分支、红级文件零改动。

## 一、改动文件清单（6 个，均在白名单内）
1. `源码工作区/v0714-independent-20261024/02_后端/homework_web/telemetry/models.py`（改）：ClientEvent 增 correlation_id(CharField(64), blank, default="", db_index)；新增 FeedbackStatus(TextChoices)、FEEDBACK_CATEGORIES(8 类)、CATEGORY_CHOICES、FeedbackTicket、FeedbackStatusLog。
2. `.../telemetry/views.py`（改）：_parse_event 接收并校验 correlation_id；post_events 落库该字段；新增 post_feedback、my_feedback；响应体保持 {accepted,deduped,received}。
3. `.../telemetry/feedback_views.py`（新增）：教师列表/流转逻辑（feedback_list、feedback_transition、transition_status），不挂路由、不碰 dashboard/urls.py；列表支持 ?correlation_id=&status=&student_id= 过滤，并对输出做 html.escape（廖版原文有 XSS，已修）。
4. `.../telemetry/urls.py`（改）：只新增 /api/feedback/、/api/feedback/mine/ 两条。
5. `.../telemetry/admin.py`（改）：注册 FeedbackTicket、FeedbackStatusLog。
6. `.../telemetry/tests_merge.py`（新增）：11 例（≥8），自举兼容 pytest 与 manage.py test。
7. `docs/evidence/SC-04/telemetry-merge.md`（新增）：并集表、裁决记录、原始输出、REQ。

注：`git status` 另有 `?? .../skills/` 与 `?? .../00_客户端事件回传接口契约...`（如有）为 E2E3E4 agent 并行产出，本卡未触碰。

## 二、字段并集表（摘要，详见证据文档 §2）
- ClientEvent：洪版 10 字段（event_type/student_id/machine_id(128)/assignment_id(128)/app_version/payload/dedup_key/fingerprint/client_event_at/created_at）全部保留；+ 廖版 correlation_id → 裁决 CharField(64), blank, db_index=True。
- FeedbackTicket：student_id 可空（廖版必填→裁决可空，契约 §5 允许空串）；category 8 类封闭枚举，非法→400 不 fallback（廖版静默 other 未采纳）；content/context/correlation_id/status/created_at/updated_at 保留。
- FeedbackStatusLog：ticket FK + from_status/to_status/operator/changed_at 原样并入。
- 8 类 category：video_playback / download / ai_check / submission / login_sync / ui_display / performance / other。
- 状态：pending→accepted→fixed→replied→closed，closed 终态，旁支（任意态→closed）保留。
- 未采纳廖版：ok/duplicates/rejected 响应体、进程内 500/h 限流、dedup_key 必填、逐条 rejected 部分入库——全部按契约取洪版。

## 三、机器判据原始输出
- V1 `grep -c correlation_id telemetry/models.py telemetry/views.py` → 3 / 5（各 ≥1）PASS
- V2 `grep -c "class FeedbackTicket\|class FeedbackStatusLog" telemetry/models.py` → 2 PASS
- V3 `python -m pytest telemetry/tests_merge.py -q` → `11 passed in 3.06s` PASS（无需 pytest-django，tests_merge.py 自举）
- V4 同异常 10 次 → ClientEvent=10, EventFingerprint=1, count=10 PASS
- V5 非法 category → 400 且 FeedbackTicket.count=0 PASS
- V6 `git status --short` 无红级文件 PASS（urls.py/dashboard/urls.py/settings.py/migrations/**/.git/**/.gitleaksignore 零改动）
- 补充全量回归：`manage.py test telemetry`（模型直建表）→ `Ran 29 tests ... OK`（18 旧 + 11 新，无回归）。

## 四、8 个测试逐项原始输出
```
platform win32 -- Python 3.14.10, pytest-9.2.0
rootdir: ...homework_web
collected 11 items
telemetry/tests_merge.py::EventsMergeTests::test_01_same_anomaly_10_times_one_fingerprint_count_10 PASSED [  9%]
telemetry/tests_merge.py::EventsMergeTests::test_02_same_dedup_key_replay_deduped_1 PASSED [ 18%]
telemetry/tests_merge.py::EventsMergeTests::test_06_batch_51_returns_400_atomic PASSED [ 27%]
telemetry/tests_merge.py::EventsMergeTests::test_07_no_token_401_unconfigured_503 PASSED [ 36%]
telemetry/tests_merge.py::EventsMergeTests::test_09_correlation_id_parsed_into_event PASSED [ 45%]
telemetry/tests_merge.py::FeedbackMergeTests::test_03_invalid_category_returns_400_no_fallback PASSED [ 54%]
telemetry/tests_merge.py::FeedbackMergeTests::test_04_ticket_queryable_by_correlation_id PASSED [ 63%]
telemetry/tests_merge.py::FeedbackMergeTests::test_05_empty_student_id_can_submit_feedback PASSED [ 72%]
telemetry/tests_merge.py::FeedbackMergeTests::test_08_feedback_status_full_transition_chain PASSED [ 81%]
telemetry/tests_merge.py::FeedbackMergeTests::test_08b_side_branch_pending_to_closed_allowed PASSED [ 90%]
telemetry/tests_merge.py::FeedbackMergeTests::test_09_my_feedback_filters_by_student_id PASSED [100%]
============================= 11 passed in 4.14s ==============================
```
8 项映射：①test_01 ②test_02 ③test_03 ④test_04 ⑤test_05 ⑥test_06 ⑦test_07 ⑧test_08+test_08b，全 PASSED。

## 五、REQ（需主控执行）
1. **REQ-dashboard_urls-teacher-feedback（教师后台路由，重要）**：任务卡禁止改 dashboard/urls.py，廖版教师列表/流转原挂 dashboard/feedback.py。逻辑已落 telemetry/feedback_views.py，请在 homework_web/urls.py（或 telemetry/urls.py）补：
```python
from telemetry import feedback_views
path("teacher/feedback/", feedback_views.feedback_list, name="feedback-list"),
path("teacher/feedback/<int:ticket_id>/transition/", feedback_views.feedback_transition, name="feedback-transition"),
```
两视图均 @login_required，流转额外 @require_POST。学生端两条路由不依赖此 REQ；若不挂后台，transition_status() 仍可被任意后台复用。
2. **REQ-makemigrations-telemetry**：请合并后执行 `python manage.py makemigrations telemetry` 与 `python manage.py test telemetry dashboard -v 1`。本卡未生成迁移（禁改 migrations/**）。

## 六、未达成红灯
无。V1–V6 全 PASS，11/11 + 29/29 全绿。
说明：用真实迁移（尚未生成）跑 `manage.py test telemetry` 会报 `no such table: telemetry_feedbackticket` / `no such column: correlation_id`，这是未生成迁移的预期状态，不是代码缺陷；pytest 自举路径与模型直建表路径均已全绿，主控补齐迁移后复跑即可。
```

</details>

<details><summary>[2622] 2026-12-01 01:12:34 · USER</summary>

```text
T-B4（SC-31 metrics.md 六指标定稿）完成回报。

## 一、改动文件清单（仅 2 个，均为新增，未碰任何红级/看板代码/selectors.py/契约正文）
1. `D:\Dev\StudyCheck\源码工作区\v0714-independent-20261024\02_后端\docs\metrics.md`（20053 字节，即逻辑路径 `02_后端/docs/metrics.md`，贴 Django 项目）
2. `D:\Dev\StudyCheck\docs\evidence\SC-31\metrics-crosscheck.md`（16616 字节）

未执行任何 git 写操作；`git status --short` 对这两项均为 `??`（未跟踪新增），其余改动来自 T-B2 等其他 agent。

## 二、6 个指标名称与一句话公式
1. 完成率 completion_rate：`round(100 × 分子|done∩total| ÷ 分母|total|, 1)`，分母走 `active_students()`，分母 0 → 未设置。
2. 按时率 on_time_rate：`round(100 × 分子按时人数 ÷ 分母在用账号应交人数, 1)`，须视频双阈值(0.85/0.90)+提交 `received_at ≤ effective_deadline` 同时满足。
3. 有效时长 effective_seconds：时长 = Σ`learning_sessions.effective_seconds`；比例 = `round(100 × 分子有效秒数合计 ÷ 分母谱系视频时长合计, 1)`，禁 `required_seconds`/1200 兜底。
4. 正确率 accuracy_rate（按题计数定稿）：`round(100 × 分子答对题数 correct_items ÷ 分母可判分题数 answerable_items, 1)`；本期不落库不上线，禁 `score_percent`/`pass_rate` 冒名。
5. 剩余 remaining：视频维 `分母target_video_count − recognized_unique_count`；作业维 `max(0, total − current)`；汇总 `Σ remaining_video_count`。
6. 风险 risk/learning_risk：报表侧 5 类阈值标记；分组侧令 `rate = round(100 × 分子recognized_unique_count ÷ 分母target_video_count,1)`，`<60.0%` 高 / `<80.0%` 中 / 否则稳，分母 0 不触发。

每个指标均给齐 名称/公式/数据源/口径边界/谁消费/反例 六字段；所有百分率写清分子分母。

## 三、验收命令原文与实际输出（仓库根 D:\Dev\StudyCheck 执行）
V1（实际路径）：`$ grep -c "^## " 源码工作区/v0714-independent-20261024/02_后端/docs/metrics.md` → `6`；`grep -n "^## "` 显示 6 行二级标题（完成率/按时率/有效时长/正确率/剩余/风险）。
V1（任务卡字面）：`$ grep -c "^## " 02_后端/docs/metrics.md` → `grep: 02_后端/docs/metrics.md: No such file or directory`，`EXIT=2`。
V2（任务卡字面）：`$ grep -c "公式\|数据源\|口径边界\|谁消费\|反例" 02_后端/docs/metrics.md` → 同样 `No such file or directory`，`EXIT=2`。
V2（实际路径）：同命令指向 `源码工作区/v0714-independent-20261024/02_后端/docs/metrics.md` → `31`（≥30，PASS），`EXIT=0`。
V3：`grep -n "%" <两文件> | grep -v 分子` → 无输出（无裸百分率）；`grep -n "正确率" metrics.md` 共 7 处，全部位于定义节/变更记录/反例内，无裸词无定义。

## 四、未达成红灯与原因
**唯一红灯：V1/V2 的字面命令因路径不存在失败（EXIT=2）。** 原因：仓库根没有 `02_后端/` 目录，真实后端树在 `源码工作区/v0714-independent-20261024/02_后端/`；T-B2 的 `dashboard/`、T-B3 的 `receiver/` 也都落在这棵树下，而 `docs/evidence/` 在仓库根。我按主控方案《方案_0.13.0并入主线…》决策 2「落 `02_后端/docs/metrics.md`（贴 Django 项目，不落仓库根）」选了 Django 树内路径（此前已发消息问你，尚未收到回复）。
请裁决：
- 若认可 A（Django 树内）：V2 请用全路径执行，我判据实得 31，V1=6，V3 通过；
- 若必须让字面命令命中：回复 B，我把同一文件再落一份到仓库根 `02_后端/docs/metrics.md`（会多出 1 个文件，需你确认不违反「只两文件」纪律）。

## 五、保留项（不伪装已解决，均非 T-B4 实现范围）
1. 正确率口径已定稿，但当前无逐题判分落库字段，本期不实现不上线。
2. 当前 release/0.13.0 无 `selectors.completion_rate`/`on_time_rate`，草案行号 `selectors.py:36/94-95/235/275`、`reports.py:320/42/44/46` 失效，crosscheck 已逐条给出实测更正（实际 `on_time_readonly.py:61-62`、`selectors.py:44`、`reports.py:311/39/41/43`）。
3. 风险阈值可配+审计、按时率页面挂载日期未拍板；风险两套标记定为「并存各自场景」不强行合并。
4. H2 `affected_students` 与风险标记口径已划清边界，SC-34 排序用前者。
5. 冯思语金标准复算签字（SC-31 第 7 条 N/A）不代签。
```

</details>

<details><summary>[2640] 2026-12-01 01:13:33 · USER</summary>

```text
已按你确认的 A 路径落盘，两文件**确实存在**，无需补写。刚才复核的原始输出如下（若你那侧查不到，怀疑是 cwd 不同或反斜杠路径在 Git Bash 下未解析；请用正斜杠绝对路径重试）。

## 绝对路径（ls -l 原文）
$ ls -l "D:/Dev/StudyCheck/源码工作区/v0714-independent-20261024/02_后端/docs/metrics.md" "D:/Dev/StudyCheck/docs/evidence/SC-31/metrics-crosscheck.md"
-rw-r--r-- 1 hong2 197609 20053 Dec  1 01:11 D:/Dev/StudyCheck/源码工作区/v0714-independent-20261024/02_后端/docs/metrics.md
-rw-r--r-- 1 hong2 197609 16626 Dec  1 01:12 D:/Dev/StudyCheck/docs/evidence/SC-31/metrics-crosscheck.md

$ find "D:/Dev/StudyCheck" \( -name "metrics.md" -o -name "metrics-crosscheck.md" \) 2>/dev/null
D:/Dev/StudyCheck/docs/evidence/SC-31/metrics-crosscheck.md
D:/Dev/StudyCheck/源码工作区/v0714-independent-20261024/02_后端/docs/metrics.md

$ git status --short -- <上述两路径>
?? docs/evidence/SC-31/metrics-crosscheck.md
?? 源码工作区/v0714-independent-20261024/02_后端/docs/metrics.md
（git check-ignore 均未被忽略；二者均为未跟踪新增，符合只新增两文件的纪律）

## V1（原文 + 输出）
$ grep -c "^## " "D:/Dev/StudyCheck/源码工作区/v0714-independent-20261024/02_后端/docs/metrics.md"
6
$ grep -n "^## " <同上>
33:## 1. 完成率（completion_rate）
42:## 2. 按时率（on_time_rate）
51:## 3. 有效时长（effective_seconds / effective_duration）
60:## 4. 正确率（accuracy_rate）
69:## 5. 剩余（remaining_video_count / remaining_assignment_count）
78:## 6. 风险（risk / learning_risk / risks）

## V2（原文 + 输出）
$ grep -c "公式\|数据源\|口径边界\|谁消费\|反例" "D:/Dev/StudyCheck/源码工作区/v0714-independent-20261024/02_后端/docs/metrics.md"
31
EXIT=0

## V3（原文 + 输出）
$ grep -n "%" <metrics.md> <metrics-crosscheck.md> | grep -v 分子
（无输出，即无裸百分率）
$ grep -c "正确率" <metrics.md>
7（全部位于定义节/变更记录/反例内，无裸词无定义）

结论：V1=6、V2=31≥30、V3 通过，唯一此前的红灯已按你确认的 A 路径消除（V2 请按你消息所述改用 `源码工作区/v0714-independent-20261024/02_后端/docs/metrics.md` 执行）。T-B4 全部产出与回报已在前一条消息给出，我的四个任务（#16–#19）均已标记 completed。
```

</details>

<details><summary>[2659] 2026-12-01 01:15:44 · USER</summary>

```text
T-E2E3E4 完成。全程未执行任何 git 写操作、未切分支、未碰红级文件。

## 改动文件清单（均为本卡产出路径）
1. `源码工作区/v0714-independent-20261024/skills/video-study-md-builder/`（新增，唯一副本，9 个文件：SKILL.md / agents/openai.yaml / assets×2 / references×3 / scripts/study_md_pipeline.py）
2. `源码工作区/v0714-independent-20261024/tools/verify/check_episode_md.py`（改：--verify-remote、±2s、24h 缓存、出稿拦截、URL 规范化 8 规则）
3. `.github/workflows/ci.yml`（md-check 从双重 exit 0 改为真门禁）
4. `docs/evidence/SC-42/`：`skill-merge.md`、`verify-commands.txt`、`gen_input/{episodes,questions,project}.json`、`generated_10ep/26-E2E-001_SC42正向样例_逐集个人作业.md` + `build-report.json`
5. `docs/evidence/SC-41/`：`correction.md`、`verify-commands.txt`、`ci-md-check.txt`、`negative_wrong_link.md`、`remote-fixture.json`

## 验收命令原文与实际输出（机器判 V1–V6）
工作根：`源码工作区/v0714-independent-20261024`（V1–V4）；仓根（V5–V6）。
- V1 `find skills -maxdepth 2 -name SKILL.md | wc -l` → `1`；`grep -n rubric skills/video-study-md-builder/SKILL.md` → 5 行，含「100-point」「题目 60 + 作业 40」「rubric entries must sum to the outer points」；`grep -rnE "10 分|10分|total 10[^0-9]"` → `NO_EXACT_10_RESIDUE`。
- V2 skill 生成 10 集：`study_md_pipeline.py build ...` → `built ...: 10 tasks`；`validate` → `[PASS] ... 10 tasks`；`check_episode_md.py <目录> --strict` → `[通过] 10 集，ERROR 0，WARN 0 / 合计：1 份，ERROR 0，WARN 0`，`EXIT=0`。
- V3 `python tools/verify/check_episode_md.py --help | grep -c verify-remote` → `1`（自定义 usage 避免 usage 行重复命中）。
- V4 正：`--verify-remote --remote-fixture ...` → `EXIT=0`、`[出稿校验] 远端校验通过，允许出稿`。V4 负（P008→?p=35、P035→?p=36）：`EXIT=1`，输出 `ERROR 2`：`P008 远端时长偏差超过 ±2s：本地 953s vs 远端 732s`、`P035 ... 本地 732s vs 远端 262s`、`[出稿拦截] 远端校验未通过 2 项，禁止出稿`。真实网络模式同样 EXIT=1。
- V5 `grep -c "exit 0" .github/workflows/ci.yml` → `0`；md-check 段内 → `0`；`grep -c "check_episode_md.py"` → `2`。YAML 解析通过，md-check 3 步。
- V6 `git diff --name-only` → 4 个 tracked 文件。

## CI 门禁实测（本地模拟 CI run 块同逻辑）
正常态：正向 --strict 0 ERROR → 正向远端 fixture 0 ERROR → 负向报红 EXIT=1 → 全程通过。
三态失败均实测非 0：缺 skill → exit 1；缺 CLI → exit 1；负向样例未报红（拿合规目录当负向目标）→ exit 1。

## 远端/缓存说明
本机真实 API 可达：`api.bilibili.com/x/web-interface/view?bvid=BV1tDsgzxECr` → code=0、172 pages。正向样例联网与 fixture 两种模式均 EXIT=0，负向两种模式均 EXIT=1。`--verify-remote` 的真实网络路径（urllib，超时 10s）完整保留；CI 固定走 `remote-fixture.json`（真值取自该 BV 真实分P：p8=953、p9=777、p35=732、p36=262），理由已写入 `docs/evidence/SC-41/ci-md-check.txt`：runner 出网不稳、需可复现、避免 B 站改稿引发偶发红。缓存落 `tools/verify/.cache/`，实测 25h 过期缓存不命中（offline → ERROR 10 EXIT=1）、24h 内缓存命中（EXIT=0）。

## 更正说明（未静默改数字）
`docs/evidence/SC-41/correction.md`：11 张来自自制样本 `K1_模拟11张卡错链.md`（k2_acceptance.json `synthetic_bad.mismatch_count=11`，05_黄君御.md:106/:342）；原件 `first_attached`（sha256 A3DD…2B96EB7）实测 `verified 37/39, mismatch 2`，即 P008/P035（05_黄君御.md:343、SC-41-verify.md:19）。已在证据中显式写明更正与理由。

## REQ
无。未发现需要改红级文件的需求。

## 未达成/需注意
1. V6 严格字面「只含本卡产出路径」在当前共享工作区不成立：`git diff --name-only` 另有 `02_后端/receiver/timer_store.py` 与 `03_前端/workflows/course_view.py`，属 T-B3 另一 agent 的并发改动，我未触碰。我自身改动 0 越界、0 红级文件。
2. 我此前就落点发过确认消息但未收到回复，按 v0714 为「主干」落点推进（与 V2/V3 工具路径同根、SC-42 审计口径一致）。若你要求落仓根 `skills/`，移动即可（无需 git 写），但 V2/V3 的工具路径仍应指 v0714。
3. 本地 AI 知识库不可用（ima/tencent_docs/tencent_drive/tencent_meeting 均 exchange_failed，workbuddy_library 无命中）；两份 skill 实体来自打包交付区与论文板块 zip，逐字节完全相同，合并过程已写入 SC-42 证据。
4. 负向样例是 11 卡聚焦样本（P001–P010 + P035），非原文 39 集原件（该原件未在本仓留存）；已在更正说明中明示，未冒充原件。
```

</details>

<details><summary>[2666] 2026-12-01 01:16:19 · USER</summary>

```text
收到落点确认。已按追加要求补完 CI 双位置探测：

`.github/workflows/ci.yml` md-check 段现在先循环探测 `../../skills/video-study-md-builder`（仓根）与 `skills/video-study-md-builder`（v0714）并打印「发现/未发现」，随后只校验 v0714 那份存在——仓根副本存在与否都不改变真跑目标，v0714 缺失即 exit 1（报错文案明确「仓根副本不算数」）。skill/CLI/正反向样例的后续真跑全部使用 v0714 路径。

复验结果：
- V5 `grep -c "exit 0" .github/workflows/ci.yml` = 0；md-check 段内 = 0；`grep -c "check_episode_md.py"` = 2；双位置探测行存在；YAML 解析通过。
- 更新后的 md-check 本地实跑输出：
  `未发现 skill：../../skills/video-study-md-builder` / `发现 skill：skills/video-study-md-builder` → 正向 `--strict` 0 ERROR → 正向远端 fixture 0 ERROR → 负向 P008/P035 `ERROR 2` + `[出稿拦截]` → 「md-check 通过：双位置已探测，仅 v0714 真跑」。
- `docs/evidence/SC-41/ci-md-check.txt` 已追加该补充证据。

其余交付不变（V1–V4 全绿、无 REQ、无红级文件、无 git 写操作）。两份 skill 逐字节相同、知识库不可用均已如实写入 SC-42 证据，未造差异。
```

</details>

<details><summary>[2670] 2026-12-01 01:16:35 · USER</summary>

```text
T-B3 · SC-33 有效时长接线 已完成。全程未执行任何 git 写操作，未切分支，未改红级文件。

【改动文件清单】（均在我卡允许路径内）
1. M 源码工作区/v0714-independent-20261024/02_后端/receiver/timer_store.py（由 398 行 → 约 1000 行）
2. M 源码工作区/v0714-independent-20261024/03_前端/workflows/course_view.py
3. ?? 源码工作区/v0714-independent-20261024/02_后端/receiver/test_timer_decision_sc33.py（新增）
4. ?? docs/evidence/SC-33/three_cases.md、docs/evidence/SC-33/_raw_run.txt（新增）
说明：交接包 hq_1130 的 SC-33 追加段（491 行纯函数+参数审计）已从临时目录读入并追加进 timer_store.py；未整包覆盖仓库，未触碰其它交接文件。git diff 中另有 ci.yml / check_episode_md.py 等改动是 r2-e2e3e4 的，不是我的。

【D1–D5 逐条落实位置】
- D1 禁兜底：`timer_store.py:336 resolve_duration_seconds()` 分母优先级 config→video.duration→platform，取不到 duration_unknown=true、留 0；`course_view.py:955 _d1_duration_resolution()` 同口径，永不读 watch_required_seconds 当分母。V1 `grep -c 兜底秒数 timer_store.py`=0。
- D2 required/duration 拆分：`timer_store.py:162 _view()` 同时返回 required_seconds / duration_seconds / duration_unknown；`:275 create_session` 与 `:215 get_or_create_session` 分别落两字段；`:458 apply_heartbeat` 心跳侧也按解析结果更新。未知只写 duration_unknown=true，不写 0、不回落 required。
- D3 低监管归零：`timer_store.py:360 normalize_position_seconds()`，`official_page_low` 会话 position 固定 0；`apply_heartbeat` 入口即调用（:417 附近）。前端 `repair_durations._plan_item` 既有同口径（position 清 0）。
- D4 运行时自愈挂 `_build_course_view`：`course_view.py:1030` 逐卡条件触发（仅 declared>0 才修），`:1034 repair_item_watch_durations`，`:1107 patch_course_changes` 一次性回写；无一次性脚本、无 migrations 改动。
- D5 clamp 规则：`repair_durations._plan_item`（既有唯一实现）duration 双向改声明值、max_position/last_position 单向钳 min(现值,声明)、watched_seconds 不钳、判定只信 video_duration_seconds；我新增的 `_d1_duration_resolution` 保证前端只从该口径取声明值。

【30 秒阈值 + server_epoch 时间基准】
- `timer_store.py:39 DEFAULT_HEARTBEAT_GAP_THRESHOLD=30.0`、`SC33_GAP_SECONDS=30.0`（旧 15 秒作废）。
- `apply_heartbeat` 中 SC-33 接线（`:525-560`）：每跳后取该会话全量心跳，用 `server_epoch` 作事实时间戳调用 `evaluate_effective_seconds`，以绝对值覆盖 `learning_sessions.effective_seconds`；client_timestamp 只写审计列不参与累计。审计字段落 `learning_heartbeats.sc33_audit`（格式 `sc33-r1|gap=30|policy=lenient|low=…|segments=…|effective=…`）；老库通过 `_ensure_column` 运行时幂等补列，无迁移文件。
- 最小可用接入用 lenient + low_confidence 标记（老客户端不上报 interaction/speed），否则保守策略会把全部有效时长清零；纯函数默认仍是 conservative。

【41 秒 / 4609 秒 / duration=0 三行原始输出】（`python -m unittest receiver.test_timer_decision_sc33 -v` 实跑）
```
case=41s卡         backend.denominator=      41s front.declared=      41s source=config    duration_unknown=False required_is_separate=90s
case=4609s卡       backend.denominator=    4609s front.declared=    4609s source=config    duration_unknown=False required_is_separate=90s
case=duration=0   backend.denominator=       0s front.declared=       0s source=unknown   duration_unknown=True  required_is_separate=90s
```
三行均无固定秒数兜底。全量 17 项测试 OK（8 种心跳序列 + 5 项缺字段/配置审计 + D1/D2/D3 + 三行对照 + 幂等）。

【幂等断言原始输出】
```
test_second_call_does_not_write_again (receiver.test_timer_decision_sc33.CourseViewIdempotencyTests.test_second_call_does_not_write_again) ... ok
```
断言：monkeypatch `repair_durations.patch_course_changes` 计数，连续两次 `_build_course_view` 后计数仍为 1，第二次无额外写库。

【验收机器判】
- V1 `grep -c 兜底秒数 timer_store.py` → 0 ✅
- V2 `grep -c "evaluate_effective_seconds" timer_store.py` → 4 ✅
- V3 三行对照全过；`three_cases.md` 与 `_raw_run.txt` 中兜底秒数计数 → 0 ✅
- V4 幂等断言 ok ✅
- `python -m py_compile` 两个源码模块均 OK；从 02_后端可导入 course_view。

【REQ】无（未发现需改红级文件的情况）。

【未达成红灯及原因】无。
备注（非阻塞、不在我卡授权文件内）：`receiver_server.py:120` 配置项仍名 `heartbeat_gap_threshold_seconds=15.0` 并显式传给 `apply_heartbeat`；SC-33 判定已固定用 30.0、不再受该参数影响，若后续要清理配置默认值需另派单改 receiver_server.py。
```

</details>

<details><summary>[2700] 2026-12-01 01:18:22 · USER</summary>

```text
收到拍板口径，已逐条核对并补了一处红灯收紧后回报（其余口径不变、判据不改）。

【按拍板逐条核对结果】
- D1 禁兜底 ✅：`resolve_duration_seconds()`（timer_store.py:336）优先级 config→video.duration→platform，取不到 `duration_unknown=true` 且对外返回 0；`_d1_duration_resolution()`（course_view.py:955）前端同口径。V1 兜底秒数计数=0。
- D2 required/duration 拆分 ✅（本次收紧）：原实现在未知时会把 `duration_seconds=0` 写进库，与拍板「未知只写 duration_unknown:true，绝不写 0」有偏差。已修正：
  · `duration_seconds` 列改为可空（`:135` DDL 由 `REAL NOT NULL DEFAULT 0` → `REAL`）；
  · `create_session`（`:277`）未知时写 NULL，只写 `duration_unknown=1`；
  · `apply_heartbeat`（`:453`）未知路径只 `UPDATE duration_unknown=1`，不写 0；
  · `_view`（`:162`）对外仍返回 0（满足 D1「返回 0」），由 `duration_unknown` 区分「未知」与「真 0 秒」；
  · 新增 `test_d2_unknown_never_persists_zero`，直接查库断言 `duration_seconds IS NULL` 且 `duration_unknown=1`，create 与 heartbeat 两侧都覆盖。
- D3 低监管归零 ✅：`normalize_position_seconds()`（`:360`），official_page_low 会话 position 固定 0；apply_heartbeat 入口即调用。
- D4 运行时自愈 ✅：挂 `_build_course_view`（course_view.py:1030 条件触发、:1034 逐卡修、:1107 一次性回写），幂等断言 ok；无一次性脚本、无迁移文件。
- D5 clamp ✅：沿用 `repair_durations._plan_item` 唯一实现（duration 双向改声明值、position 单向钳 min、watched_seconds 不钳、只信 video_duration_seconds），我的解析助手不读 watch_required_seconds 当分母。
- 阈值 30.0s / server_epoch ✅：`SC33_GAP_SECONDS=30.0`（`:39`）；SC-33 接线用 server_epoch 作时间基准、client_timestamp 只审计（`:525-560`）。

【重跑结果】18 项全过（原 17 + 新增 D2 落库断言 1），三行对照输出不变：
```
case=41s卡         backend.denominator=      41s front.declared=      41s source=config    duration_unknown=False required_is_separate=90s
case=4609s卡       backend.denominator=    4609s front.declared=    4609s source=config    duration_unknown=False required_is_separate=90s
case=duration=0   backend.denominator=       0s front.declared=       0s source=unknown   duration_unknown=True  required_is_separate=90s
```
幂等断言：`test_second_call_does_not_write_again ... ok`（第二次调用 patch 计数仍为 1）。

【验收】V1=0 ✅；V2=4 ✅；V3 三行及证据文件兜底秒数计数均为 0 ✅；V4 幂等 ok ✅；py_compile OK。证据 `docs/evidence/SC-33/three_cases.md` 与 `_raw_run.txt` 已同步为 18 项。

【REQ】无。【未达成红灯】无。repair_queue 整组消失口径属 r2-e2e3e4 范围，我未触碰。全程无 git 写操作、未切分支、未改红级文件。
```

</details>

<details><summary>[2701] 2026-12-01 01:18:22 · USER</summary>

```text
[Framework Auto-Notification]
Teammate "r2-b3" completed successfully.
Task: 推进 SC-33 接线
Duration: 15m 53s
```

</details>

<details><summary>[2716] 2026-12-01 01:19:22 · USER</summary>

```text
持续推进下去，我睡觉了，晚安
```

</details>

<details><summary>[2857] 2026-12-01 01:33:10 · USER</summary>

```text
T-C1C2C3 已完成。工作目录 `源码工作区/v0714-independent-20261024`，分支 `release/0.13.0` 未变，未执行任何 git 写操作。

【改动文件清单】
1. `03_前端/services/telemetry_sink.py`（新增，约 366 行）：`report_event()`/`report_feedback()`/`flush()`；顶层 `correlation_id`；断网队列 + 429/5xx 保留；批量 50 切片；访问凭据只从 `storage/config_store` 读、只进请求头；8 类 category 封闭校验、非法即拒绝；反馈 context 白名单 + 文本脱敏；开关 `STUDYCHECK_TELEMETRY_ENABLED=0` / `set_enabled(False)` → 零采集零请求；保留 `write_crash_report`/`report_video_error`/`flush_pending`/`startup_attach` 兼容入口。
2. `03_前端/tests/test_telemetry_sink.py`（新增，9 例）。
3. `03_前端/web_ui_probe/app.js`（仅末尾追加自执行块，既有逻辑零改动）：链式 `window.onerror` + `unhandledrejection` 监听，统一 forward 到 sink，不带凭据/作答内容，失败静默。
4. `docs/evidence/SC-04/client-integration.md`（新增）：反馈包解压清单（最近3日志 + update_state.json + 环境摘要 + 契约白名单定位字段）、脱敏口径、REQ、验收判据。

红级文件零改动：`homework_web/urls.py`、`dashboard/urls.py`、`settings.py`、`web_desktop_app.py`、`index.html`、`migrations/**`、`.git/**`、`.gitleaksignore`。`git status` 里另有他人并行产出（support.js、test_v0711_update_manifest_direct.py），非本卡。

【9 例测试原始输出（py -3.14 -m pytest ... -v）】
```
platform win32 -- Python 3.14.10, pytest-9.2.0, pluggy-1.7.0
rootdir: D:\Dev\StudyCheck\源码工作区\v0714-independent-20261024
collected 9 items
03_前端/tests/test_telemetry_sink.py::test_report_event_single PASSED    [ 11%]
03_前端/tests/test_telemetry_sink.py::test_flush_batches_at_most_50 PASSED [ 22%]
03_前端/tests/test_telemetry_sink.py::test_dedup PASSED                  [ 33%]
03_前端/tests/test_telemetry_sink.py::test_429_keeps_pending PASSED      [ 44%]
03_前端/tests/test_telemetry_sink.py::test_offline_resend PASSED         [ 55%]
03_前端/tests/test_telemetry_sink.py::test_feedback_category_validation PASSED [ 66%]
03_前端/tests/test_telemetry_sink.py::test_disabled_zero_requests PASSED [ 77%]
03_前端/tests/test_telemetry_sink.py::test_feedback_package_is_desensitized PASSED [ 88%]
03_前端/tests/test_telemetry_sink.py::test_crash_and_video_error_helpers PASSED [100%]
============================== 9 passed in 1.12s ==============================
```
必测 8 项全部覆盖：单条、批量、dedup、429 保留、断网重发、分类校验、开关零请求、反馈包脱敏；第 9 例为崩溃/视频错误兼容入口。

【V1–V4 命令与结果】
- V1 `py -3.14 -m pytest 03_前端/tests/test_telemetry_sink.py -q`（v0714）→ `......... [100%]` / `9 passed in 0.94s` → PASS
- V2 `grep -c "window.onerror\|unhandledrejection" 03_前端/web_ui_probe/app.js` → `5`（≥2）→ PASS
- V3 `grep -c "token\|reference_answer\|STUDYCHECK_EVAL" docs/evidence/SC-04/client-integration.md` → `0` → PASS（注意：正文把配置字段名也改成中文描述，避免字面自匹配）
- V4 `grep -c "report_feedback\|report_event" 03_前端/services/telemetry_sink.py` → `6`（≥2）→ PASS
- 附：`node --check 03_前端/web_ui_probe/app.js` → OK

【REQ（本卡不改，需主控执行）】
1. REQ-startup-desktop-app：`desktop_app.py` 的 `main()` 首行加 `import app_logging; app_logging.setup_logging()`（顶部补 import）。
2. REQ-startup-web-desktop-app（红级，只写 REQ）：`web_desktop_app.py` 启动后加同一行。
3. REQ-app-logging-source：仓库当前**没有** `app_logging.py`，请主控从廖一涵交接包 `04_新增文件/.../03_前端/app_logging.py` 落库，否则上面两行会导入失败。
4. REQ-local-telemetry-route（红级）：`web_desktop_app.py` 的 `do_POST` 加 `/api/telemetry/report` 分支调用 `services.telemetry_sink.report_event(...)`，或注入 `window.__studycheckTelemetry.reportEvent` 桥（app.js 已优先走该桥）。

【红灯原因】
无测试红灯。未达成项全部是红级/清单外文件，按纪律只给 REQ。另：首次运行 pytest 时环境在会话收尾清理 Temp 下 `pytest-current` 符号链接触发 PermissionError，已改为测试内用 `tempfile.mkdtemp` 隔离、不使用 pytest 的 tmp_path，复跑 V1 干净通过。

【协作提醒】T-D2D3 也要改 `app.js`（renderDifficultyBadge）；我的块追加在文件末尾约 3181 行起，请主控合并时保留，勿整体覆盖。
```

</details>

<details><summary>[2872] 2026-12-01 01:33:41 · USER</summary>

```text
补充一处交付更新（其余不变）：按 r3-ui 的 T-D2D3 桥接协调，我在 `docs/evidence/SC-04/client-integration.md` 的 REQ-local-telemetry-route 补了 `window.__studycheckTelemetry` 桥的两个方法约定——`reportEvent(event)` 对应 `/api/telemetry/report`、`reportFeedback(payload)` 对应 `/api/feedback/submit` 回落，并注明异常静默成功。复验 V3 计数仍为 0，V1/V2/V4 不受影响。app.js 我不再改动，r3-ui 会在我的末尾块之后追加 renderDifficultyBadge。
```

</details>

<details><summary>[2878] 2026-12-01 01:33:54 · USER</summary>

```text
T-D2D3（r3-ui）已完成，中文回报如下。

【改动文件清单】（仅 3 个，均未触碰红级文件）
1. 新建 `源码工作区/v0714-independent-20261024/03_前端/web_ui_probe/core/support.js`（反馈提交逻辑，复用 telemetry_sink.report_feedback()，8 类 category，成功/失败可见提示）
2. 修改 `源码工作区/v0714-independent-20261024/03_前端/web_ui_probe/app.js`：仅在末尾追加 DIFFICULTY_LEVELS + renderDifficultyBadge() + 一次自调用（35 行）。r3-client 的 window.onerror/unhandledrejection 在其之前（46 行），两方改动共存无覆盖，git diff 共 81 insertions。
3. 新建 `docs/evidence/SC-24/ui-req.md`：4 段精确 old/new 插入上下文 + 给主控 REQ 原文。
`git status` 显示红级文件（index.html/web_desktop_app.py/settings.py/urls.py/migrations/**/.gitleaksignore）零改动。

【node --check 原始输出】
$ node --check "03_前端/web_ui_probe/core/support.js" 2>&1
（无输出）
exit=0

$ node --check "03_前端/web_ui_probe/app.js" 2>&1
（无输出）
exit=0

【V1–V4 命令与结果】（工作目录 源码工作区/v0714-independent-20261024）
V1 `node --check 03_前端/web_ui_probe/core/support.js` → exit=0，无输出。PASS
V2 `node --check 03_前端/web_ui_probe/app.js` → exit=0，无输出。PASS
V3 `grep -c "video_playback\|download\|ai_check\|submission\|login_sync\|ui_display\|performance\|other" 03_前端/web_ui_probe/core/support.js` → 输出 18（≥8）。PASS。注：8 个 category 在 FEEDBACK_CATEGORIES 与 CATEGORY_LABELS 中各占一行，确保按行计数达标。
V4 `grep -c '^\*\*old\*\*\|^\*\*new\*\*' docs/evidence/SC-24/ui-req.md` → 输出 8（4 段 old + 4 段 new，≥3 段）。PASS。另用 Python 逐段校验：4 段 old 均在 index.html 中精确命中，长度分别 288/233/225/145，无失真。

【给主控的 REQ 原文】（ui-req.md §5，可直接复制执行）
REQ-SC24-R3（红级，主控执行；r3-ui 未改这些文件）：

1) index.html 按 ui-req.md 第 1–4 段 old/new 精确替换：
   - 顶栏「更多」抽屉加 `<button id="submitFeedbackButton">提交反馈</button>`；
   - toast 前加 `<dialog id="feedbackDialog">` 反馈弹窗（8 类 category 的 `<select id="feedbackCategory">`、textarea#feedbackContent、p#feedbackStatus、submit#feedbackSubmitButton）；
   - app.js 之后加 `<script src="core/support.js?v=20261201-r3"></script>`；
   - hero 内 #courseTitle 之后加 `<div id="difficultyBadgeHost" data-difficulty="A"></div>`。

2) web_desktop_app.py（红级）新增本地桥接端点 POST /api/feedback/submit：
   - 入参 JSON：{category, content, context, student_id}；
   - 直接调用 telemetry_sink.report_feedback(category=..., content=..., context=..., student_id=...)，非法 category 由 sink 抛 ValueError → 返回 400；sink 返回 None（关闭上报）→ 返回 `{ok:true, skipped:true}`；成功 → 返回 `{ok:true, ticket: event}`；
   - 响应统一 `{ok:true/false, error?}` 以兼容 app.js 的 api()；
   - 令牌、队列、脱敏、429 退避全部复用 sink，端点内不得自行实现 HTTP 上报。

3) 可选桥：在 index.html 内联脚本或本地服务注入 `window.__studycheckTelemetry.reportFeedback(payload)`，内部转调 /api/feedback/submit。support.js 已做「桥优先、无桥走端点」双路径，不注入也能工作。注意 r3-client 的 app.js 用的是 `window.__studycheckTelemetry.reportEvent`，建议桥对象同时提供 reportEvent 与 reportFeedback 两个方法。

4) 难度档位数据：后端/数据层把档位写入 #difficultyBadgeHost 的 data-difficulty（A/B/C）；动态变更后调用 `window.renderDifficultyBadge()`。

5) 样式（若需要）：为 .difficulty-badge / .difficulty-desc / #feedbackStatus[data-state] 补一条 CSS；非红级样式文件可由主控决定落点，r3-ui 未创建样式文件。

验收：node --check core/support.js = 0；node --check app.js = 0；grep -c 8 类 category ≥ 8；ui-req.md ≥3 段 old/new 上下文（实为 4 段）。

【红灯原因】
V1–V4 全绿，无机器判失败。但端到端功能仍为红灯，需主控执行 REQ 才能转绿，原因：
1. index.html 是红级，我只写 REQ 未改；未替换前「提交反馈」按钮、反馈弹窗、support.js script 引用、难度徽标容器都不存在，前端逻辑虽已落盘但页面上看不到入口。
2. web_desktop_app.py 是红级，/api/feedback/submit 端点未落地；桥对象也未注入，反馈目前只能组装并调用（会走 fallback 端点但 404），不能真正把工单送到 telemetry_sink。
3. 契约 §10 原写 8 类枚举「需 M1a 定稿后回填」，但 r3-client 已落地的 telemetry_sink.FEEDBACK_CATEGORIES 与任务卡 V3 一致给出 8 值，我以落地实现为准，未自造值；若主控另有 M1a 定稿值需同步改 support.js 与 ui-req.md 两处。
4. 反馈包脱敏与令牌处理完全依赖 sink，未在前端复现，属于刻意设计而非遗漏。
```

</details>

<details><summary>[2882] 2026-12-01 01:34:00 · USER</summary>

```text
收到。客户端卡产出已冻结：app.js、telemetry_sink.py、test_telemetry_sink.py、client-integration.md 四文件不再改动；REQ-local-telemetry-route、两个启动入口及 app_logging.py 落库交主控处理。我这边无待回报项。
```

</details>

<details><summary>[2887] 2026-12-01 01:34:23 · USER</summary>

```text
补充一处（T-D2D3 的 ui-req.md §5 REQ 第 3 条口径更新，与 r3-client 已对齐，请以此版为准替换我上一条回报中的第 3 条）：

3) 桥对象（与 r3-client 的 REQ-local-telemetry-route 已对齐）：本地服务注入
   window.__studycheckTelemetry.reportEvent(event)（事件上报）与
   window.__studycheckTelemetry.reportFeedback(payload)（反馈提交），
   桥内任何异常静默成功；回落端点分别为 /api/telemetry/report 与 /api/feedback/submit。
   support.js 已做「桥优先、无桥走端点」双路径，不注入也能工作；透传 §5 工单字段
   （student_id/category/content/context/correlation_id），不带 dedup_key，
   脱敏与 context 白名单全部由 sink 负责，前端不重复实现。

其余 REQ 第 1/2/4/5 条与 V1–V4 结果不变。复核：V4=8 行 old/new，4 段 old 与 index.html 精确匹配；support.js 与 app.js 的 node --check 均 exit=0。
```

</details>

<details><summary>[2915] 2026-12-01 01:36:07 · USER</summary>

```text
T-H1H2 隔离见证已完成，两个证据文件（绝对路径）：
1) D:\Dev\StudyCheck\docs\evidence\SC-WITNESS\H1_smoke.md
2) D:\Dev\StudyCheck\docs\evidence\SC-WITNESS\H2_recompute.md

H1 11 步：齐全。S01–S11 逐步均有命令、未改写原始输出、实测耗时（11 个 ### Sxx 标题 / 11 个命令块 / 11 个耗时块，另含前置 P0）。但 11/11 判 BLOCKED，无一步冒充 PASS。逐步命令累计耗时 17919 ms（含 P0 共 18307 ms），不是冒烟实测耗时，不能据此判 SC-21#3 PASS。

H2 三个关键数字（从原始 fixture 独立脚本复算，0 个 dashboard import）：15 个字段、27 个组、7 个整组消失。与系统值（内存中运行 repair_queue 的 stdout/stderr）及 R1_R2_verify_matrix.md 的 `repair_queue fields=15` 逐项 diff 为空；矩阵里的 `24 passed` 是 pytest 用例数、`6 指标/30 字段` 属 SC-31，不是同一计量对象。证据文件中贴出的脚本已复跑验证可复现。机器判据自检：V1=11 步齐全、V2 含 27/7/15 与脚本全文、V3 两文件均含「隔离 agent」与「2026-12-01」。

红灯原因：
- 红灯1（阻断级）：`docs/smoke_checklist.md` 在工作区与 `git log --all` 历史中均 0 命中，清单原文（每步操作/期望/出错日志）不可得，11 步名称只能取自任务书原文（安装→首启引导→导入MD→在线播放→下载播放→作答→自查→提交→回执→检查更新→一键反馈）。
- 红灯2（环境级）：隔离会话只有只读 CLI，无桌面客户端/GUI，无法完成任一真实冒烟动作，也无法产出截图/录屏/真实 HTTP 响应。
- 红灯3（数据级）：S09 `user_data/reports/` 下 0 个回执文件；S11 仓库内无 `feedback_submit.js`（T-D2D3 正在新建）。
H2 本身无红灯，仅观察项：系统告警 OLD_URL_SYNTHESIZED 17/27、KEY_FALLBACK 64/64，不影响指标 diff。

纪律遵守：未 git 写操作、未切分支、未改业务文件；未读 selectors.py/analytics.py/reports.py/on_time_readonly.py 实现源码；git status 中 SC-WITNESS 之外的 `03_前端/app_logging.py`、`tests/test_app_logging.py` 是 r3-client 的产出，非我创建。
```

</details>

<details><summary>[2916] 2026-12-01 01:36:07 · USER</summary>

```text
[Framework Auto-Notification]
Teammate "r3-witness" completed successfully.
Task: 执行隔离见证复算
Duration: 8m 54s
```

</details>

<details><summary>[2956] 2026-12-01 01:40:02 · USER</summary>

```text
顺手向我汇报一下进度
```

</details>

<details><summary>[2960] 2026-12-01 01:41:13 · USER</summary>

```text
目标依旧是pdf完全实现
```

</details>

<details><summary>[2970] 2026-12-01 01:41:46 · USER</summary>

```text
给一个现在的综合进度呢
```

</details>

<details><summary>[2975] 2026-12-01 01:42:07 · USER</summary>

```text
量化一下进度
```

</details>

<details><summary>[2984] 2026-12-01 01:42:48 · USER</summary>

```text
@"D:\\微信\\xwechat_files\\wxid_goxd63pe66mv32_3c00\\msg\\file\\2026-11\\StudyCheck项目组_项目说明与改进任务书.pdf" 这个哈
```

</details>

<details><summary>[3004] 2026-12-01 01:43:38 · USER</summary>

```text
全量全速推进下去，晚安
```

</details>

<details><summary>[3009] 2026-12-01 01:48:44 · USER</summary>

```text
继续干 @"C:\\Users\\hong2\\Downloads\\workbuddy-muse-guide.md" 我给你找了个力工，你看看能不能用上
```

</details>

<details><summary>[3034] 2026-12-01 01:51:35 · USER</summary>

```text
重活交给muse处理，协作方法告诉你了，你们也可以通过md沟通交流，反正他占token消耗大头，继续原定任务吧
```

</details>

<details><summary>[3286] 2026-12-01 02:18:15 · USER</summary>

```text

```

</details>

<details><summary>[3939] 2026-12-01 04:27:10 · USER</summary>

```text
Gate 5 看板可见性验证完成，全部产出落地。

【文件】
1. 脚本：D:\Dev\StudyCheck\源码工作区\v0714-independent-20261024\tools\verify\dashboard_visibility.py
2. 证据 MD：D:\Dev\StudyCheck\docs\evidence\SC-34\dashboard-visibility-20261201.md
3. 证据 JSON：D:\Dev\StudyCheck\docs\evidence\SC-34\dashboard-visibility-20261201.json

【关键命令】
- py -3.14 tools/verify/dashboard_visibility.py --help  → 可用（argparse 正常）
- py -3.14 tools/verify/dashboard_visibility.py  → 退出码 0

【链路与耗时】
- 本地拉起真实 Django WSGI HTTP 服务（127.0.0.1 随机端口，CI 同款测试环境变量 DJANGO_SECRET_KEY/DJANGO_DATABASE_PATH 等指向临时目录，未碰真实库；TELEMETRY_API_TOKEN 运行时随机生成，证据中脱敏为 Bearer c4-b***）。
- 真实 HTTP POST /api/telemetry/events/（Bearer 令牌），投递 1 条契约合规 video_error 事件：payload 含 failure_reason=video_unavailable、bvid=BV1GATE5XY01（BV+10 位）、p=1（正整数）→ HTTP 200 {"accepted": 1, "deduped": 0, "received": 1}。
- 轮询服务端可见：ClientEvent 行存在 + dashboard.repair_queue.build_repair_queue H2 聚合命中 group_id=VID-GATE5-VIS-VERIFY-BV1GATE5XY01-p1。首次可见耗时 0.288 秒（远小于 300 秒上限），fingerprint=af86fcb97c9a8371b7d364068ac5a5d38d20ad2f，dedup_key/correlation_id 均已记录。

【结论】
- API/service 层：PASS（事件只经真实 HTTP API 投递，无任何手插数据库；入库 + 看板 ORM 数据源 + H2 聚合三层均可见）。
- 教师浏览器真链路：BLOCKED。原因：仓库不存在公开 telemetry 只读端点（telemetry/urls.py 仅 POST 事件/日志包 + login_required 教师路由），教师看板只读路由在红级 dashboard/urls.py，不可直改。本次可见性验证为服务端 ORM/聚合层，已在证据中明确写明不代表教师浏览器真链路。

【REQ（需主控裁决，未直改红级文件）】
REQ-GATE5-1：请在 dashboard/urls.py 增加教师只读 telemetry 端点（如 GET /teacher/api/telemetry/events，login_required + 教师角色校验），供教师浏览器真链路可见性验证与 SC-34 看板页使用。建议视图放 telemetry 或 dashboard 非红级模块，只读、无写操作。

【红线遵守】未做任何 git 写操作；未修改 urls.py/settings.py/web_desktop_app.py/index.html/migrations 等红级文件；只新增了 tools/verify 脚本与 docs/evidence 两个证据文件。
```

</details>

<details><summary>[3955] 2026-12-01 04:27:48 · USER</summary>

```text
PDF 覆盖审计完成，两份文件已落盘：

1. 文件路径
- D:\Dev\StudyCheck\docs\evidence\PDF_COVERAGE_20261201.md（表 A 卡片总览 / 表 B 逐条 128 行 / 表 C 8 门禁 / 表 D 剩余动作排序 / blocker 前 10 / 口径注记）
- D:\Dev\StudyCheck\docs\evidence\PDF_COVERAGE_20261201.json（generated_at / source / summary / cards / gates / remaining_actions，机器可读，已用 py -3.14 校验合法性，与 MD 计数一致）

2. 覆盖量：29 卡全量、128 条验收原文（基线口径 109 计分条 + 19 N/A；本审计 N/A 记 17、计分条 111，差异来自 SC-25 拆分与 SC-44/45 的 N/A 重分类，已在口径注记说明）。SC-14/32/35/43/44 五张本期不做卡按 NOT RUN 覆盖，未遗漏。

3. 状态计数（条级）：PASS 37 / FAIL 44 / BLOCKED 8 / NOT RUN 22 / N/A 17 → 验收级 PASS 率 37/111 ≈ 33.3%。
卡级：PASS 2（SC-02、SC-21）/ FAIL 20 / NOT RUN 5 / N/A 2。
门禁（表 C）：PASS 2（Gate 6、Gate 7 待复核）/ FAIL 5（Gate 2/3/4/5/8）/ BLOCKED 1（Gate 1 本地 PASS/remote BLOCKED）→ NOT READY，与你给的口径完全一致。
注意：本审计比主控 61.5/109（56.4%）严格——基线 PARTIAL 全部映射 FAIL 并列明缺口，两口径并列不可互替，已写入文件头。

4. 主要 blocker 前 10：
①无 remote CI（挡 Gate 1 及 6 条 BLOCKED）；②0.13.0 未抬版、无候选包（挡 Gate 2）；③真机 11 步冒烟从未发生（挡 Gate 3）；④SC-08 快照未实现+回滚演练未做（挡 Gate 4）；⑤异常→看板 5 分钟真链路无计时证据（挡 Gate 5）；⑥24 张 verify 结论全待核（挡 Gate 8）；⑦SC-41/42/45 主干接入为零；⑧SC-13 客户端收口缺（定时补报/打包清单/开关）；⑨SC-09 测试服未安装（deploy.sh 无回滚、webhook 空）；⑩SC-23"三处"字面不成立+16 处审计缺失、SC-31 正确率无口径。

5. 无法读取的文件：无。必读 1–8 全部读到；24 张 verify 全部存在且均为骨架（结论栏"待核"，与 Gate 8 FAIL 吻合）；另读了五份分人验收底稿作逐条判定依据。

6. 判定要点（供你复核）：
- 12-01 新证据升级为 PASS 的条目：SC-01-2（gitleaks 归零基线 217）、SC-07-2（CHANGELOG）、SC-12-1（R3 双入口钩子）、SC-23-3（R2-B2 名单统一）、SC-42-3（generated_10ep 10 集/10 评分块+本地 CI MD 正向 0 ERROR，建议你复核"Skill 生成链"归属）、SC-45-1/2/3（R1-E1）。
- BLOCKED 8 条：SC-03×3、SC-23-2、SC-33-3、SC-41-4、SC-45-5/6，全部是 remote/真机/干净机/CI 基准类外部阻塞， remote 首跑后可批量转绿。
- SC-24-5（难度档位）按 PDF 口径判 FAIL，MD 缩范围口径 N/A 作为备选写入，待你裁定；SC-41-6 原件实测仅 2 张错配（P008/P035），验收目标需更正也标了待裁定。
- 表 D 第 7 项已写明：填 24 张 verify 结论时可直接引用本审计表 B 逐条判定作输入。

未执行任何 git 写操作，未改业务代码，只新增上述两个审计文件。
```

</details>

<details><summary>[4016] 2026-12-01 04:31:15 · USER</summary>

```text
Gate 4 升级/回滚演练完成，结论：**BLOCKED（0.13.0 候选包不存在，不编造）**。

## 交付文件（3 个，均为新增，未动任何既有文件）
1. `源码工作区/v0714-independent-20261024/tools/release/upgrade_rollback_drill.py`
   - CLI 全齐：--version / --from-version / --installer / --portable / --from-portable / --workdir / --dry-run（默认）/ --execute / --selftest / --json / --report
   - 只做只读校验 + workdir 演练；有安全护栏（拒绝 workdir 指向真实 user_data、仓库根、release 包目录）；不执行安装器 GUI
2. `docs/evidence/SC-08/upgrade-rollback-drill-20261201.md`（含命令记录表、场景结论、真机必做清单）
3. `docs/evidence/SC-08/upgrade-rollback-drill-20261201.json`（schema_version=1，含起止时间、版本、包哈希、场景/步骤/证据/结论、5 条真机 NOT RUN 步骤）

## 命令结果
- `py -3.14 tools/release/upgrade_rollback_drill.py --help` → 退出码 0（完成标准 1）
- 默认 dry-run `--version 0.13.0 --from-version 0.12.1` → 退出码 1，2s：P1 候选包 **BLOCKED**（0.13.0 安装包/便携包在 release*/ 下均不存在）、P2 基线包 PASS（完成标准 2、3）

## 场景结论
- P1 候选包 0.13.0 校验：**BLOCKED**（包缺失，实测 `release安装包/` 最新只有 0.12.1）
- P2 基线包 0.12.1 校验：**PASS**（sha256 `1ff2fe11…9aa25845`、178,806,232 字节、包内 version.json=0.12.1，与 SC-02/SC-22 记录一致）
- T1 工具自测（0.12.1→0.12.1 同版本全流程，workdir 模拟，22.15s）：**PASS**——E1 解压/E2 建合成 user_data 基线哈希/E3 快照备份/E4 staging 版本标记/E5 覆盖 2108 个程序文件不碰 user_data/E6 升级前后哈希全一致/E7 回退恢复后哈希全一致。**已在证据里写明：这只是工具自测，不是 Gate 4 通过**
- D1/D2（真实 0.12.1→0.13.0 升级/回滚演练）：**BLOCKED**（候选包缺失）
- R1–R5 真机必做步骤（exe GUI 覆盖安装、热更新 stage=ready、坏版本二次启动自动回退+错误上报、真实 user_data 回退启动、服务端清单/DB 快照）：全部 **NOT RUN**，如实列出不伪装

## 是否需要主控 REQ
需要 2 项：
1. **REQ：构建 0.13.0 候选包**（安装包 + 便携包，VERSION/APP_VERSION 切 0.13.0）——解阻塞 P1 后即可用 `--execute` 在 workdir 跑 D1/D2 真演练。
2. **REQ：SC-22 M6 真机演练排期**（rollback-0.13.0.md §5 第 1 条），工具侧 R1–R5 清单已给出真机须做什么。

未做任何 git 写操作；未触碰真实 user_data、生产清单与 release 包目录；演练写入均在 `%TEMP%\studycheck-drill\selftest-0.12.1-to-0.13.0-*`。
```

</details>

<details><summary>[4020] 2026-12-01 04:31:36 · USER</summary>

```text
[Framework Auto-Notification]
Teammate "gate4-upgrade" completed successfully.
Task: 实现升级回滚演练工具
Duration: 7m 25s
```

</details>

<details><summary>[4081] 2026-12-01 04:45:08 · USER</summary>

```text
Gate 8 verify-conclusions 任务完成，全部产出已落盘。

## 产出文件
1. 24 张核查表全部更新（SC-01/02/03/04/05/06/07/08/09/11/12/13/15/21/22/23/24/25/31/33/34/41/42/45），无漏卡、无"待核"残留（脚本实测 0 处）。
2. 汇总 Markdown：D:\Dev\StudyCheck\docs\evidence\SC-08-verify-summary-20261201.md
3. 汇总 JSON：D:\Dev\StudyCheck\docs\evidence\SC-08-verify-summary-20261201.json（schema/generateed_at/cards/summary，MD/JSON 数字一致已脚本校验）
4. 结果文件：C:\Users\hong2\workbuddy-muse\outbox\verify-conclusions.result.md

## 关键数量（已校验一致）
- cards 24 / items 106（计分 97 = 106 − 9 N/A）
- PASS 36 / FAIL 40 / BLOCKED 20 / NOT RUN 1 / N/A 9
- verify 口径 PASS 率 36/97 = 37.1%；PDF 全量口径 37/111 = 33.3% 并列注明
- 卡级：PASS 卡 1（SC-02）、FAIL 卡 19、BLOCKED 卡 3（SC-21/22/25）、N/A 卡 1（SC-15）

## 口径与纪律
- 汇总明确写入：开发实现线（R1/R2 机器判 15/15、保守实现分 56.4%）与发版验收线（37.1%/33.3%）不是同一口径、不可互替；发版结论 NOT READY。
- Gate 8 判 FAIL，未判 PASS（gates_status 中 gate_8 = FAIL）。
- 每条 PASS 均有可复现命令+证据路径+复核人（verify-conclusions agent）+日期 2026-12-01；无"代码存在 = PASS"。
- BLOCKED 均注明外部条件（无 remote/无真机/无干净机/无候选包/无反馈通道/需他人执行）。
- R1/R2 矩阵仅作实现线佐证；PDF 原文验收标准逐卡保留未弱化。
- SC-21/22/24/25 中 PDF 记 N/A 的"需他人执行/连续运行"条目按 BLOCKED 判（按任务特殊判定要求），PDF 口径在各卡备注保留，两口径并列。
- 未执行任何 git 写操作；未改业务代码、契约正文、R1_R2_verify_matrix.md、PDF_COVERAGE 既有文件。

最大剩余 blocker 顶部三项：①配置 remote 跑首轮 Actions（解锁 6 条 BLOCKED）；②抬版 0.13.0 重跑一致性（Gate 2）；③独立成员真机冒烟 M1/M2（解锁 SC-21/SC-22）。
```

</details>

<details><summary>[4082] 2026-12-01 04:45:08 · USER</summary>

```text
[Framework Auto-Notification]
Teammate "verify-conclusions" completed successfully.
Task: 填写 24 张 verify 结论
Duration: 10m 19s
```

</details>

<details><summary>[4280] 2026-12-01 05:15:52 · USER</summary>

```text
SC-08 快照/回退代码层实现完成。注意：任务书里的 services/version_manager.py 不存在，实际在 update/version_manager.py（704 行，与 SC-08-verify.md #1 引用一致），已按实际路径实施。

【交付文件】
1. 新增 `源码工作区/v0714-independent-20261024/03_前端/services/user_data_snapshot.py`（约 430 行）：
   - create_snapshot：快照落 `<user_data>/backups/user_data_snapshot_<YYYYMMDD-HHMMSS>/`，目录复制 + manifest.json（相对路径/大小/sha256/时间）；排除 downloads/logs/runtime/backups/__pycache__ 整目录 + 11 种视频大媒体扩展名 + 单文件 >64MB（os.walk 剪枝，视频目录不枚举）；保留最近 N 份默认 3 可配；清理只对 backups 直属且名字严格匹配白名单正则的快照目录用 rmtree，绝不动用户根目录。
   - restore_snapshot：只覆盖 manifest 登记文件、不删未跟踪大文件；返回恢复前后 sha256 对比与 matched_snapshot 标志；坏快照文件不写回、相对路径防穿越。
   - 磁盘空间检查：disk_usage 剩余 < 估计体积+50MB 余量 → skipped_low_disk + warning，不抛异常不阻塞升级。
   - report_rollback_error：走 telemetry_sink 安全接口（event_type=log, kind=auto_rollback，detail 脱敏，按天+版本对去重）；禁用/异常时静默返回 None、零采集零请求。
2. 修改 `update/version_manager.py`（+30 行）：record_start_result 与 startup_plan 两处 rollback 分支接 _notify_rollback（懒加载+try/except 全包，独立脚本场景 services 导不进来也不炸）。
3. 新增 `tests/test_user_data_snapshot.py`（13 项）+ 证据 `docs/evidence/SC-08/user-data-snapshot-implementation-20261201.md` + 测试原始输出 `docs/evidence/SC-08/user-data-snapshot-tests-raw-20261201.txt`。

【测试】Python 3.14.10 / pytest 9.2.0，cwd=03_前端：
- 新增 13 项全过（快照创建/排除视频/保留份数/恢复哈希一致/未跟踪文件保留/坏快照拒写/路径穿越拦截/空间不足跳过/disk_usage 异常/遥测禁用零请求/入队+脱敏/sink 崩溃静默/连启2次失败回退+上报1条事件/上报异常不影响回退）。
- 相关回归：+test_self_repair_and_version_takeover 33 + test_auto_updater 11 + test_telemetry_sink 9 = 66 passed。
- 全量默认轮（不含 playback_suite）：341 passed in 25.01s，零失败。
- 全部用临时目录（pytest --basetemp 指向仓库 tmp），未写真实 user_data。

【明确声明】代码层实现完成；真机崩溃回退（R3）与真实升级+恢复演练（R4）仍 NOT RUN/BLOCKED，需 0.13.0 候选包 + Gate 4 联动，不构成 SC-08-2/3 验收通过。

【仍需主控决策的 REQ】
1. 快照未接线升级入口（actions.py 的 prepare_hot_update 下载前调 create_snapshot）——文件不在禁改清单但属热更新主链路，是否本次接线请定夺；当前快照能力可被演练工具/恢复入口独立调用。
2. 若需在启动入口（web_desktop_app.py，红级）接线，按规矩只提 REQ 未改。
3. 设置页"从快照恢复"UI 入口未做（SC-08-3 verify 表备注项，属 UI 范围）。
4. SC-08-verify.md #1/#4 复核时建议改判口径为"代码层 PASS + 真机验收待 Gate 4"，#2/#3 仍 BLOCKED。

禁改清单（web_desktop_app.py、index.html、settings.py、urls.py、migrations/**、.gitleaksignore）全程未触碰；无 git 写操作。
```

</details>

<details><summary>[4281] 2026-12-01 05:15:52 · USER</summary>

```text
[Framework Auto-Notification]
Teammate "sc08-snapshot" completed successfully.
Task: 实现 SC-08 快照回退
Duration: 7m 11s
```

</details>

<details><summary>[4558] 2026-12-01 05:43:01 · USER</summary>

```text
SC-33 #2「规则参数可在后台配置，修改有审计记录」后端入口层已完成并全绿。

交付文件（分支 release/0.13.0，无 git 写操作，红级文件零触碰）：
1. 视图（新增）：02_后端/homework_web/dashboard/sc33_config.py
   - GET /teacher/api/sc33-params：教师/管理员可见当前参数、配置路径、最后一条审计记录。
   - POST 同路径：仅接受 receiver 的 PARAM_FIELD_NAMES 五个字段；非法字段/越界/非法 missing_field_policy → 400 且不写配置不写审计（校验在 receiver 的 _validate_param_updates，先校验后写盘）；合法修改返回 before/after 并追加 *.audit.jsonl（actor/changed_at/reason/changes{from,to}）。
   - 权限 @roles_required("teacher","admin")（未登录 302、student 403）；未豁免 CSRF。
   - 配置路径：env SC33_DECISION_PARAMS_PATH 优先，默认 review_results.db 同目录 timer_decision_config.json（receiver 现有 audit/config 目录）；未改 settings.py。
   - timer_store 用 importlib 按路径装载，不污染 sys.path；未改 receiver 任何文件、未改判定算法。
2. 测试（新增）：dashboard/tests_sc33_config.py，覆盖：未登录 302、student GET/POST 403、teacher GET 默认参数、staff 读写、非法字段 400、越界 400、空 updates 400、合法修改 before/after+配置落盘、审计逐次追加且 GET last_audit 指向最新一条。
3. REQ（必须由主控落）：plans/REQ-GATE33-sc33-config-routes.md —— dashboard/urls.py 红级禁改，请主控在 urlpatterns 追加一条：
   path("teacher/api/sc33-params", sc33_config.sc33_params, name="teacher-api-sc33-params")
   （一条即可，GET/POST 在视图内分流；位置无排序要求，建议放 telemetry-visibility 那组附近。）

测试证据：
- 命令：homework_web 目录下 DJANGO_DEBUG=true + ..\.venv-studycheck\Scripts\python.exe manage.py test dashboard.tests_sc33_config -v 2
- 退出码 0；Ran 11 tests — OK（11 通过 / 0 失败）。原始日志：docs/evidence/SC-33/backend-config-test-20261201.log
- 测试用"完整站点 urlconf + 本路由"作临时 ROOT_URLCONF 验证，主控落路由后复跑应直接全绿。
- 证据文档：docs/evidence/SC-33/backend-config-20261201.md 与 backend-config-20261201.json

边界声明：
- receiver 运行时 apply_heartbeat 目前仍用模块常量（SC33_GAP_SECONDS 等），把配置文件接入判定属接线工作，本卡未动。
- 未声称 SC-33 #3 学生端/真机一致性已闭合（仍 BLOCKED）。
```

</details>

<details><summary>[4562] 2026-12-01 05:43:15 · USER</summary>

```text
[Framework Auto-Notification]
Teammate "sc33-config" completed successfully.
Task: 实现 SC-33 后台配置
Duration: 6m 19s
```

</details>

<details><summary>[4639] 2026-12-01 05:54:48 · USER</summary>

```text
SC-34 错误看板数据层实现完成，测试 18/18 全过。

## 新增文件（均为绿区，红级文件零改动，无 git 写操作）
1. `源码工作区/v0714-independent-20261024/02_后端/homework_web/dashboard/error_analytics.py` — 聚合层 5 个纯函数（兼容 ClientEvent 实例与 dict）：
   - `version_rates`：错误率 = 该版本 error/crash/video_error 事件数 / 该版本全部事件数 × 100，分母 0 → None，不编造用户数；
   - `top_fingerprints`：按 fingerprint 聚合 count/event_type/latest_payload_sample/first_seen/last_seen，样本白名单+160 字符截断+堆栈 [stack elided]，无学生姓名/完整崩溃栈；
   - `trend`：按服务端 created_at 日/小时桶，非法 bucket 抛 ValueError；
   - `affected_students`：student_id 去重，空白不计；
   - `compare_versions`：rate_a/rate_b/delta/direction，任一侧无事件 → delta/direction None。
2. `dashboard/error_dashboard.py` — `GET /teacher/api/error-dashboard` 只读 JSON（schema studycheck.error_dashboard.v1），roles_required(teacher, admin)，参数 from_version/to_version/version/days/limit/bucket，默认 30 天窗口、事件上限 20000、limit 默认 10，非法参数 400。
3. `dashboard/tests_error_dashboard.py` — 18 测试：错误率、分母 0→None、Top10 截断、趋势桶、受影响学生去重、compare delta/up、脱敏、未登录 302/学生 403/教师 200/管理员 200/POST 405、非法参数 400、days 窗口过滤。
4. 证据：`docs/evidence/SC-34/error-dashboard-implementation-20261201.md` 与 `.json`。

## 测试结果
- `DJANGO_DEBUG=true python manage.py test dashboard.tests_error_dashboard` → Ran 18 tests, OK（18/18）
- 回归冒烟：dashboard.tests_sc33_config + dashboard.tests_repair_queue → 11 tests OK
- 运行解释器：workbuddy env default（Django 5.2.17）；测试用 override_settings(ROOT_URLCONF) 模式，路由落地后无需改测试。

## REQ-SC34-ROUTE（dashboard/urls.py 红级，需主控落地）
```python
# imports 行加入 error_dashboard
path("teacher/api/error-dashboard", error_dashboard.error_dashboard, name="teacher-api-error-dashboard"),
```

## 结论口径
- 数据/实现层 PASS：5 项验收能力齐，数据走 ClientEvent 真实入库路径，无 fixture（ERROR_FIXTURE_PATH 不存在也未引入）。
- SC-34 verify #5 仍 FAIL：灰度真实数据缺、默认版本配对未做（需显式 ?from_version=&to_version=）。
- 教师浏览器 GUI 仍 BLOCKED：JSON 端点足以验收数据层，页面未做。
```

</details>

<details><summary>[4643] 2026-12-01 05:55:00 · USER</summary>

```text
[Framework Auto-Notification]
Teammate "sc34-dashboard" completed successfully.
Task: 实现 SC-34 错误看板
Duration: 6m 16s
```

</details>

<details><summary>[4685] 2026-12-01 08:04:56 · USER</summary>

```text
继续
```

</details>

<details><summary>[4686] 2026-12-01 08:05:03 · USER</summary>

```text
<cb_summary>
Summary of the conversation so far:
The conversation is between an AI agent and a user.
Use this to get up to speed, and continue helping the user as the AI agent.
Some contents may be omitted, indicated by "<omitted />".

<previous_user_message>

全量全速推进下去，晚安

</previous_user_message>

<previous_assistant_message>
429 您的使用量已超出频率限制，将在 2026-12-02 00:44:23 UTC+8 重置，您也可以切换其他模型继续使用。 (01a22d8e35be7c7499440b5270555d71/430f53b6-1aa2-4088-bed3-bb78dae4b6a9)
</previous_assistant_message>

<previous_user_message>

继续干 @"C:\\Users\\hong2\\Downloads\\workbuddy-muse-guide.md" 我给你找了个力工，你看看能不能用上

</previous_user_message>

<previous_tool_call>
Tool: Read
Arguments: {"file_path":"C:\\Users\\hong2\\Downloads\\workbuddy-muse-guide.md"}
<result><omitted /></result>
</previous_tool_call>

<previous_tool_call>
Tool: Bash
Arguments: {"command":"ls -la /c/Users/hong2/workbuddy-muse/inbox /c/Users/hong2/workbuddy-muse/outbox 2>/dev/null || echo MISSING","description":"检查 Muse 协作目录是否就绪"}
<result><omitted /></result>
</previous_tool_call>

<previous_tool_call>
Tool: Bash
Arguments: {"command":"cd /d/Dev/StudyCheck && git status --short | head -80 && py -3.14 scripts/verify_r1r2.py","description":"提交前查看状态并复跑校验矩阵"}
<result><omitted /></result>
</previous_tool_call>

<previous_tool_call>
Tool: Bash
Arguments: {"command":"cd /d/Dev/StudyCheck && git add -- \"源码工作区/v0714-independent-20261024/03_前端/desktop_app.py\" \"源码工作区/v0714-independent-20261024/03_前端/web_desktop_app.py\" \"源码工作区/v0714-independent-20261024/03_前端/web_ui_probe/index.html\" \"源码工作区/v0714-independent-20261024/03_前端/app_logging.py\" \"源码工作区/v0714-independent-20261024/03_前端/tests/test_app_logging.py\" docs/evidence/SC-24/R3主控REQ落地.md docs/evidence/SC-WITNESS && git commit -m \"R3主控REQ: app_logging落库+双入口钩子+本地桥接端点+SC24红级UI\" && git log -1 --oneline","description":"提交 R3 主控红级落地与见证证据"}
<result><omitted /></result>
</previous_tool_call>

<previous_tool_call>
Tool: Write
Arguments: {"content":"<omitted>","file_path":"C:\\Users\

> …（本条原文共 268584 字符，为 08:05 上下文压缩摘要，全文见 `docs/handover/20261201-conversation-full.md` 对应时间戳与 `-raw.jsonl`）…
```

</details>

<details><summary>[4687] 2026-12-01 08:05:03 · USER</summary>

```text
Please continue with the conversation based on the summarized context above. Maintain the same level of detail and helpfulness as before the summarization.
```

</details>

<details><summary>[4689] 2026-12-01 08:05:12 · USER</summary>

```text
继续
```

</details>

<details><summary>[4691] 2026-12-01 08:08:14 · USER</summary>

```text
收尾登记目前此任务所有现状写一个ai接管的md，由另一个ai接管此对话，要求，一切完全接管，写好相关所需要一切
```

</details>

<details><summary>[4722] 2026-12-01 08:10:49 · USER</summary>

```text
md内还要有全套的此对话长文本
```

</details>


### 14.5 为什么长文本不全入 Git

会话全文中含有：验收样例假令牌字符串（`[REDACTED]` 等）、测试用 Django SECRET_KEY、内部推理文本、用户本地路径。若提交进 Git，gitleaks 全历史扫描会产生新指纹并报警，**直接把 Gate 6 从 PASS 打回 FAIL**。因此：

- 主交接文档、导出脚本、索引摘要、权威计数 JSON **入 Git**；
- `docs/handover/*`（full / dialogue / clean / index / raw / FULL 自包含版）**不入 Git**，已在 `.gitignore` 明确排除；
- 主 MD 与 `-dialogue*.md` 中的假令牌类字符串已做 `[REDACTED]` 脱敏；`-full.md` 与 `-raw.jsonl` 保留原文，仅供本地接管者查阅。

---

## 15. 接管后第一小时动作序列

1. 读 §0–§2，确认红线和用户偏好。
2. 跑 `git status` + `scripts/verify_count.py` + `scripts/verify_r1r2.py`，把输出与 §3/§5 对账（若 HEAD 已前进，以实测为准并更新本文）。
3. 打开 `docs/evidence/SC-03/local-ci-closeout-20261201.md` 与 `tmp/local-ci-closeout-20261201/summary.json`，确认唯一失败仍是 §7 那条。
4. 按 §7.3 定位并修复计时会话复用缺陷；跑完三档验证，证据落盘 + 更新 KI-01/KI-08/Gate 1 + CHANGELOG + commit。
5. 若还要继续推进，从 §9 P0 第 2 项开始（remote / 抬版 / 真机）——这三项**都需要洪铭浩拍板或提供环境**，先问再做，不要自行决定。
6. 需要批量并行工作时，按 §10.1 派给 Muse；需要专项实现时按 §10.2 起 agent，并复用通用约束模板。
7. 每次改完 `plans/` 或证据后，重跑 `verify_count.py` 并同步门禁清单，**不要再手工累加数字**。

---

## 附录 A · 本轮关键决策与裁决

| 决策 | 结论 |
|---|---|
| OI-01 `old_url` 逐字节一致 | 方案 1 + 子规则：规范化后等值；`non_video_direct_link` 允许空串并豁免等值校验 |
| OI-02 `status` 三值装不下 `staged` | 删 `status`，状态只在服务端表维护 |
| OI-03 H2 fixture 口径偏差 | **改 fixture，不放宽契约**；修正后 34 组 / 0 整组消失 |
| 旧令牌 OVERRIDE | 不轮换、不停用；9 个历史 zip 单列处置 |
| PDF vs MD 验收口径 | PDF 是唯一验收标准；MD 只用于归属 |
| SC-24 #5 难度档位 | PDF 口径判 FAIL；MD 缩范围口径 N/A 作备选，**待主控裁定** |
| SC-41 附录 A.5「11 张错配」 | 原件实测仅 2 张（P008/P035），验收目标需更正，**待主控裁定** |
| 门禁 2 双口径 | 0.12.1 口径 PASS / 0.13.0 发布口径 FAIL，两种证据并列不抹掉 |

## 附录 B · 术语

| 词 | 含义 |
|---|---|
| 门禁 1–8 | 《项目说明与改进任务书》§7.3 的 8 条发版条件 |
| R1/R2/R3 | 本轮三批任务卡（见 `文件库/板块交付/20261130_汇总/`） |
| SC-xx | PDF 任务卡编号，本期 24 张做、5 张不做（SC-14/32/35/43/44） |
| 红级文件 | 只有主控可改的核心文件，见 §2.2 |
| H1 / H2 | 隔离见证：H1 = 冒烟 11 步，H2 = 修复队列独立复算 |
| H2 fixture | `02_后端/homework_web/fixtures/h2_error_fixture.json`（+ `_negative.json`） |
| verify | `plans/SC-xx-verify.md` 逐卡核查表 |
| OVERRIDE | 洪铭浩的书面裁决，优先于一般流程 |
| Muse / 夏望 | 通过 inbox/outbox 文件协作的另一台 AI 助手 |
| 实现线 / 验收线 | 功能是否做出 vs 验收是否有原始证据，不可互替 |

## 附录 C · 文档修订纪律（给接管者）

- 任何状态变更必须同时更新：`plans/SC-xx-verify.md` → `docs/evidence/verify-count-*.json`（重跑）→ `docs/release/release-checklist-0.13.0.md` → `CHANGELOG.md` → `git commit`。
- 不要只改汇总 MD 的数字；本轮的数字混乱就是这么来的。
- 发现某条结论与实测不符时，**翻回原始证据复核**，不要顺手改断言或收窄检查口径。
- 每次交接都要重写/追加本文件，保持它是唯一最新入口。

---

> **最后一句**：现在的状态是「开发线基本做完、发版线远未闭合」。接管的价值不在继续堆功能，而在**把 15 条 FAIL 和 23 条 BLOCKED 逐条变成有原始证据的 PASS**，并且全程不编造。**NOT READY 就是 NOT READY。**
