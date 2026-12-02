# Gate 4 真机演练 R1–R5（MING，2026-12-01）

> 机器：MING（小米笔记本，`hong2@100.112.31.66`）｜仓库 `D:\Dev\StudyCheck`，分支 `release/0.13.0`，HEAD `b423cca`（2026-12-01 16:17 核对一致）
> 授权：用户洪铭浩 2026-12-01 16:08 亲口授权“可以直接远程用我电脑去弄”。
> 冻结口径：0.13.0 处于“已做好、待上线”，不发版、不部署、不动生产服务与数据库；旧令牌一枚都不能停/轮换。
> 演练根目录：`D:\gate4-drill-20261201\`（演练后已按钻取流程回滚并删除，见 §7 清理）。
> 本地 HTTP（演练清单用）：`127.0.0.1:8899`，`work\httpd.py`，WMI 启动 PID 60884（已杀）。
> 先行结论：本地演练 D1+D2（12:33，`docs/evidence/SC-08/upgrade-rollback-drill-20261201.md`）是 workdir 模拟，不是真机；本文件只记真机结果。

## 0. 包哈希核对（2026-12-01 16:19 实测，全部与任务给定值一致）

| 包 | 大小 | SHA-256 | 结果 |
|---|---|---|---|
| 0.13.0 安装包 `StudyCheckSetup-v0.13.0.exe` | 172,895,559 B | `057022cc919eea9988b4ff8b5f00ab3eaa2d446c15e6a115fec077669e44f419` | ✓ |
| 0.13.0 便携包 `StudyCheck-v0.13.0-portable.zip` | 185,324,605 B | `410a8c00898b12026e1f2dfb88a3b8f57aaa25a5d17ca5011dc0d0368b685efd` | ✓ |
| 0.12.1 便携包 | 178,806,232 B | `1ff2fe11efa37c18a55be7ea1a38e78559c465bdd564f9a14b5dec069aa25845` | ✓ |
| 0.12.1 安装包 | 166,387,523 B | `6d0ca0aca51a593fde9ff928bddafc3f7f87c84395c8762e49ac0e0352a5c006` | ✓ |

生产现状（16:25 实测）：线上清单仍是 0.12.1（`updated_at` 2026-11-21 18:18:26+08:00）；服务器上 0.13.0 的 exe 与便携包均为 404（未发布）。因此 R2 热更新不能用真实下载地址，改用本地清单 + 本地包（清单 `update_manifest.json`，0.13.0，地址改写为本地 8899，sha256 不变）。

## 1. 演练环境

- MING 全程空闲：GetLastInputInfo 16:30 为 162793 秒、17:44 为 167840 秒（约 45 小时无人输入）。
- 已装 StudyCheck 0.12.1：注册表在 **HKCU**（`HKCU:\SOFTWARE\StudyCheck`），InstallDir=`D:\Dev\StudyCheck\tmp\sc032_probe\app`（SC-32 探针装的，含 system/ + user_data/ + unins000.exe，`system\version.json`=0.12.1）；`%LOCALAPPDATA%\StudyCheck` 存在但为空；探针 user_data 只读不动。
- 演练装的 `system/config/settings.json` 已改（token 原样保留 22 字符，**证据里不引用该 token 值**）：`update_manifest_url` → `http://127.0.0.1:8899/update_manifest.json`；`backend_base_url` → `http://127.0.0.1:9/`（死地址，演练期零生产写入，遥测只进本地队列）。
- 种子数据（16:47–16:48）：SC-42 样例 MD（10 集）经本地确定性解析导入成功（`ensure_task_config(prefer_codex=False)`，RUNTIME_SOURCE=local，total_count=10，course key `26-E2E-001_SC42…_bfd2681110`）；第 1 集（video_id `1d583ba3ac`，P001/day01）已存一条作答（`save_video_homework`，homework_status=completed）。注：Codex 路径会挂起（`services/codex_cli_runtime.py` reader 线程），不要用。
- 基线快照（16:50:43）：`work\baseline_hashes.json`，user_data 共 224 个文件；base 当时无 current/pending/marker/versions。

## 2. R1 安装包覆盖安装 0.13.0 — PASS

- 0.12.1 安装包 `/SILENT` 安装成功（WMI PID 37092，16:29:45–16:30:00，日志 `work\install-0.12.1.log` 末尾 "Installation process succeeded"）。实际装在 `D:\gate4-drill-20261201\install-0.12.1\StudyCheck\`，exe 139,086,081 B，version.json=0.12.1。
- 冒烟安装同法先装 0.12.1（`install-smoke.ps1`，WMI，17:44:02 EXIT 0，"Installation process succeeded"），再用 0.13.0 安装包 `/SILENT` 覆盖（17:44:58 EXIT 0，"Installation process succeeded"），version.json=0.13.0，exe=145,730,694 B（与 staging 的 0.13.0 exe 字节一致）。**这一步同时就是冒烟 S01。**
- 注：`/DIR=` 会被追加 `\StudyCheck`（实测）；注册表 InstallDir 在演练期间被改写，清理时已恢复（见 §7）。

## 3. R2 热更新到 stage=ready 后的启动验证 — PASS

- Staging（16:51:06–16:55:13，watcher `r2-stage`，MaxSec 240）：后台 worker 在 +25 秒拉本地清单，16:51:36 GET 便携包 200，pending.json 16:51:50 写好（0.13.0，ok=true，message "self-check passed"）；`update_state.json` stage=ready，current_version=0.12.1，ready_version=0.13.0，failures=0；versions/0.13.0/system/version.json=0.13.0，exe 145,730,694 B。
- 激活（16:57:28）：重新启动 0.12.1 → 交接激活 0.13.0，current.json=0.13.0（activated_at 16:57:28，previous={}，fail_count=0，last_start_ok_at 16:57:34），marker 已清，pending 已消费；0.13.0 直接启动验证 health 200 持续 120 秒（16:58:45–17:00:51，last_start_ok_at 16:58:49）。
- 数据比对（pre-activation 16:56:50 共 285 文件 vs after-activation 17:01:04 共 294 文件）：CHANGED 31 / ADDED 9 / REMOVED 0；非易失数据级差异仅 2 项，均为 0.13.0 首次启动迁移的预期行为：
  - `data/learning_progress.json`（2 个课程、20 个 item 各补一个 `id` 字段，另增顶层 `migration` 键；课程、作答、homework_saved=1 均完整）；
  - `data/first_run_state.json`（prepared_for 0.12.1→0.13.0，prepared_at 2026-12-01T16:57:34+08:00，is_first_install true→false，before/after 均为 courses=2、cards=20、homework_saved=1、readable=true，migrated.items_fixed=20，backup=`data\learning_progress.json.pre-v1.bak`）。
  - `data/homework.db` 字节一致；其余变化全是 WebView2 缓存、logs、\*.lock、\*.bak、startup_state.json 版本戳等易失项。
- **R2 结论：PASS。**

## 4. R3 升级后启动失败 → 第 2 次启动自动回退旧版 + 上报错误事件 — 部分通过（回退 ✓，上报 ✗）

### 4.1 崩溃触发（已证实有效）

- 腐化 `user_data/data/homework.db` 前 100 字节清零（`corrupt-db.py`，备份 `work\homework.db.r3bak`，sha256=`2d06e9f66f94986153cbb16312c5d18839aaa443412ddd1fdf35e4d0f8ae1d9f`，与基线一致；腐化后 sha256=`0c80f1f409c93bb896485dbb0f67da523da23f9a8131e92bf791c5ff0227eaa0`）。
- 启动时 `web_desktop_app.py:2203` 的 `submission_store.init_db`（无 try/except）抛 `sqlite3.DatabaseError: file is not a database`（`_ensure_schema`，`submission_store.py:254`），traceback 进 `user_data/logs/studycheck.log`（`[uncaught] DatabaseError`），并进遥测队列（event_type=crash）。
- 注意：腐化 settings.json 不可行（`load_config` 启动时不被调用）；此触发是版本无关的（user_data 版本共享），回退目标也会在同一坏库上崩——R3 判据是按指针切换 + `.bad` 隔离 + 事件上报，R4 再恢复库验证旧版可用。

### 4.2 第二轮（0.13.0 构建路径，2026-12-01 17:30–17:38 实证）——回退触发成功

- 前置：重登 0.12.1（headless `stage-0121.py`，pending ok，verified 17:30:36）→ 启动激活 0.12.1（current=0.12.1，previous=0.13.0，health 200，17:32:15）→ headless 调真实 `version_manager.activate()` 两次（先 0.12.1 再 0.13.0）→ current=0.13.0，previous=0.12.1，fail_count=0；基线快照 `work\pre-r3b_hashes.json`（331 文件，17:34:17）。
- 再次腐化 db（备份已存在，不覆盖；腐化后 sha256 仍为 `0c80f1f4…`）。
- 崩溃 #1（17:34:29，watcher `r3b-crash1`，MaxSec 60）：僵尸，health down，fail_count=0；studycheck.log 1320 字节。
- 崩溃 #2（17:36:12，watcher `r3b-crash2`）：僵尸，fail_count=1，last_start_error 已记；studycheck.log 1760 字节。
- 启动 #3（17:37:51，watcher `r3b-rollback`，MaxSec 60）：**0.13.0 的 `startup_plan` 回滚成功触发**——current.json 切到 0.12.1（activated_at 17:37:56，previous={}，fail_count=0，rolled_back_from=0.13.0），`versions/0.13.0.bad` 已建，`versions/0.12.1` 完好。
- harness 说明：回滚的交接子进程（0.12.1）还没起起来就被我的 watcher 误杀——watcher 的 early-break 逻辑（父进程退出 + health down 即判定结束并 `Get-Process -Name StudyCheck | Stop-Process`）在父进程交接退出后 12 秒内就杀掉了尚在解压（PyInstaller onefile 约 10 秒以上）的子进程；故该次启动 health 从未起来、studycheck.log 无新增、无 marker、无残留进程。**这是我的 harness 缺陷，不是应用缺陷**；后续 watcher 用于交接启动时须等子进程 health 或加宽限期，不要在父进程退出后立即全杀。

### 4.3 关键缺口：回退后上报的错误事件没有落盘

- 回滚后遥测队列里只有 4 条 crash 事件，**没有 auto_rollback 事件**。`_notify_rollback` → `report_rollback_error` → `sink.report_event("log", {"kind": "auto_rollback",...})` 的代码链读起来正确，`EVENT_TYPES` 含 "log"，`redact` 存在，无循环导入；同一函数脱离应用直接调用（`test-rollback-report.py`，2026-12-01 约 17:40，同 env）**成功入队**（event_type=log，kind=auto_rollback，dedup_key=`rollback-start_failed_twice-0.13.0-0.12.1-20261201`）。因此失败只发生在冻结应用的 launcher 阶段进程内，确切原因未定位（通知路径全程静默吞异常，无日志可查）。
- 注意：队列里曾出现的那 1 条 log/auto_rollback 事件是我直接测试加进去的，约 17:40 已删掉，队列恢复为 4 条 crash 事件（真实应用生成状态）。不要误记为应用回滚上报的。
- **SC-08-2 的“回退后上报错误事件”在真机上未满足**（0.12.1 内联路径根本不尝试上报；0.13.0 路径尝试了但事件没落盘）。

### 4.4 R3 附带发现（均已实证）

1. **启动崩溃留僵尸进程**（17:03–17:08）：崩溃后进程不退出：父进程 + 子进程一直活着（CPU ~0.7 秒，空闲等待），health 始终 down，marker 残留。原因未定位（logging 无非守护线程；`install_all_hooks` 只记日志不阻塞）。后果：下一次启动拿不到命名互斥体 → `_notify_already_running()` 弹 MessageBox（Session 0 不可见且阻塞进程）；用户在真实桌面会看到“已经在运行”提示，须去任务管理器杀掉僵尸才能再启动。fail_count 照常累计（僵尸不影响 launcher 侧计数）。
2. **previous={} 时回退不可用**（17:03–17:08）：首轮三连启（fail_count 0→1→2，last_start_error="上次启动未完成（界面未就绪）"）：第 3 次启动时 `startup_plan` 见 fail_count≥2 → `rollback()` 抛 `NothingToRollbackError`（current.json previous={}，因 0.13.0 是从平装 0.12.1 热更新激活的，无 previous）→ 返回 `rollback_unavailable` → 重新拉起坏版 0.13.0 → 再撞互斥体僵尸。结论：**平装升级路径下自动回退无目标**，这是真实用户最常见的升级路径。
3. **自检残留 marker 会虚增 fail_count**（16:51:49 与 17:21:28）：`client_launcher.main()` 先 `mark_start_begin` 再处理 `--self-check`，自检退出前不清 marker。每次 `--self-check`（含热更新 staging 内的一次）都会留一个 version=当前版本的 marker；下次正常启动的 `_note_previous_start_result` 会把它算一次失败（fail_count+1）。单次自检不会单独触发回退（成功启动会归零），但一次自检 + 一次真实失败即可凑满 2 次。
4. **0.12.1 构建的回滚是内联的、无遥测上报**（17:22:34，事后对 v0.12.1 tag 源码核对确认）：17:22:29 启动 0.12.1 exe（为激活已 staging 的 0.13.0，pending 有效）时，0.12.1 的 `_note_previous_start_result` → `record_start_result(ok=False)` 在 fail_count 到 2 时**直接内联执行 rollback()**（v0.12.1 的 `record_start_result` 内含该逻辑，0.13.0 已改为由 `startup_plan` 执行）：0.12.1 → `0.12.1.bad`，current.json 切到 0.13.0（previous={}，rolled_back_from=0.12.1，activated_at 17:22:34），进程在 t+12 秒退出，health 从未起来。该内联回滚**不调 `_notify_rollback`**，遥测队列里没有 auto_rollback 事件；且 pending.json 未被该次启动消费（直至 17:27:40 的 0.13.0 恢复启动才消费）。pending 未消费的确切原因未从代码层面解释通（0.12.1 的 `startup_plan` 也有 pending 优先分支），如实记为未解异常。附带：回滚后下一次成功启动时 `cleanup_versions` 会把 `.bad` 目录整个删掉（17:27:40 恢复启动后，`0.12.1.bad` 已不存在）——`.bad` 隔离只存活到下一次成功启动，坏版本无法事后复查、回退不可撤销。17:22:34 的回退是被自检 marker 链**误触发**的（fail_count 由自检残留 + 前序计数凑满），不是真实崩溃所致——这是 fail_count 机制与自检 marker 交互的真实缺陷。
5. **应用内热更新快照未落盘**（16:51）：R2 应用内 staging 时 `prepare_hot_update` 内置的 `_snapshot_user_data_before_hot_update()` 未在 `data/backups/` 留下快照（16:53、16:55 两次核查均无；全盘亦无其他位置的快照）；同一函数脱离应用直接调用时正常（16:56:02 直接测试成功，11 文件；17:15:47 headless staging 成功，14 文件，含 homework.db 与 learning_progress.json）。原因未定位，应用日志无记录。钻取工具的快照是工具自己调的，不能等同于应用内快照。
6. **`register_version` 防覆盖保护**（17:20）：重登已是 current 或 previous 的版本会被拒绝（“版本 X 正在使用（或作为回滚目标），不能原地覆盖。请退出软件后重试。”）。绕法（已用，有记录）：先把 `versions/0.13.0` 改名为 `0.13.0.keep` 再重登，登完删掉 `.keep`。`prepare_hot_update` 清单字段须用 `portable_sha256`。

### 4.5 R3 结论

- 回退机制：**触发成功**（0.13.0 路径，指针切换 + `.bad` 隔离均符合设计）。
- 上报错误事件：**失败**（队列里无 auto_rollback 事件；0.12.1 内联路径根本不报）。
- **R3 结论：部分通过（PARTIAL）**——SC-08-2 验收标准要求“回退 + 上报”两者，缺上报即不通过。

## 5. R4 回退后旧版客户端用真实升级前 user_data 正常启动、进度/作答可用 — PASS

- 恢复 homework.db（`corrupt-db.py restore`，sha256 回到 `2d06e9f6…`，与备份一致）。
- 启动回退后的 0.12.1（watcher `r4-0121`，MaxSec 120，AutoUpdate=0）：health 200 从 t+12s 起持续，current=0.12.1，fail_count=0，last_start_ok_at 17:41:03；watcher 17:43:01 正常结束并杀掉两个 StudyCheck 进程。
- 数据比对（pre-r3b 17:34:17 共 331 文件 vs after-r4 17:43:08 共 333 文件）：CHANGED 32 / ADDED 2 / REMOVED 0；唯一非易失数据级差异是 `data/telemetry_pending.json`（r3b 的 2 条新 crash 事件入队，属预期）；其余全是 WebView2 缓存、studycheck.log 等易失项 + 2 个新增 crash 报告文件（`logs/crashes/crash-20261201-173432-*`、`crash-20261201-173613-*`）。**learning_progress.json、homework.db、任务配置、first_run_state.json 均未变**（课程、作答完整）。base versions 当时只剩 `0.12.1`（`0.13.0.bad` 已被成功启动时的 `cleanup_versions` 删掉，与 §4.4.4 的附带结论一致）。
- 附带：快照保留策略实证——`data/backups/` 里只剩 3 个快照（17:19:51、17:21:18、17:30:26），16:56:02 与 17:15:47 的快照已被 DEFAULT_KEEP=3 的剪裁删掉。
- **R4 结论：PASS。**

## 6. R5 服务端清单回退（GitHub 主源 + 服务器备用源）与数据库快照 — NOT RUN

- 涉及生产清单与数据库快照，超出本次授权（不动生产服务与数据库）。写清缺什么：需要铭浩明确授权 + 指定的清单回退操作窗口与数据库快照/恢复方案；回滚纸面方法见 `docs/release/rollback-0.13.0.md` §5（6 条 NOT RUN）。
- **R5 结论：NOT RUN。**

## 7. 清理与 MING 恢复（2026-12-01 18:55 实测）

清理脚本 `cleanup.ps1`（WMI PID 50448，日志 `ming-work/cleanup-gate4.log`）：

| 检查项 | 结果 |
|---|---|
| 卸载演练 0.12.1（`install-0.12.1\StudyCheck\unins000.exe /SILENT`） | exit=0，18:55:04 |
| 卸载冒烟 0.13.0（`smoke-install\StudyCheck\unins000.exe /SILENT`） | exit=0，18:55:06 |
| 本地 HTTP 服务器（PID 60884，127.0.0.1:8899） | 已杀 |
| 注册表 `HKCU:\SOFTWARE\StudyCheck` | **两个 Inno 卸载器把整个键删掉了**；已重建并恢复 InstallDir=`D:\Dev\StudyCheck\tmp\sc032_probe\app`、Version=0.12.1（复核通过） |
| 当天 `_MEI` 目录（`_MEI0000ca182`、`_MEI0000a9542`） | 已删；其余 `_MEI*` 均为旧目录（11-21/11-25/11-26），未动 |
| 演练根目录 `D:\gate4-drill-20261201` | 已删 |
| 探针安装（`D:\Dev\StudyCheck\tmp\sc032_probe\app`） | 完好：`system\version.json`={"version": "0.12.1"}（注：version.json 在 `system\` 下，不在 app 根目录）、`system\StudyCheck.exe` 存在、user_data 完整（config/data/downloads/imports/inbox/logs/reports/runtime/updates/update_state.json） |
| StudyCheck 进程 | 0 |
| `%LOCALAPPDATA%\StudyCheck` | 0 个文件（与演练前一致：存在但为空） |
| 清理脚本与日志（`C:\Users\hong2\cleanup.ps1`、`cleanup-gate4.log`） | 已从 MING 删除（日志已拷回本机工作区） |

工作日志已拷回本机 `~/workspace/studycheck-gate4-20261201/ming-work/`（38 个文件，3.2 MB：inno 日志、哈希快照 JSON、watcher 日志、清单、homework.db.r3bak）。MING 上 `C:\Users\hong2\` 下仍留有本次及此前会话的工作脚本（check-*.ps1、stage-*.py 等），未删（供后续复核用）。

## 8. Gate 3/4 改判建议

- **SC-08-2 → FAIL**（原 BLOCKED）：真机 R3 已跑——回退触发成功，但“上报一条错误事件”未满足（0.13.0 路径事件未落盘；0.12.1 内联路径根本不报）。另附：平装升级路径 previous={} 时回退无目标、自检 marker 虚增 fail_count、崩溃留僵尸进程，均为同机制的真实缺陷。
- **SC-08-3 → PASS**（原 BLOCKED）：真机 R4 已跑——回退后 0.12.1 在恢复的 user_data 上正常启动，学习进度/作答/任务配置哈希未变。
- **Gate 4（门禁 4）→ 仍不通过（由 BLOCKED 改判 FAIL）**：R1 PASS、R2 PASS、R4 PASS，但 R3 上报缺口 + R5 未跑。发版仍 NOT READY。
- 其余门禁（门禁 3 FAIL、门禁 8 FAIL）与本次演练无关，不改判。
- 修复建议（按优先级）：① 定位 launcher 阶段 `_notify_rollback` 事件未落盘的原因（通知路径静默吞异常、无日志）；② 0.12.1 内联回滚补上报（或统一走 `startup_plan`）；③ 平装升级路径给 previous 留一个可用回退目标（否则最常见升级路径无回退）；④ `--self-check` 退出前清 marker；⑤ 崩溃后进程应退出、不留僵尸（否则用户看到“已经在运行”且无法重进）；⑥ 查清应用内 staging 快照未落盘的原因（`_snapshot_user_data_before_hot_update` 在应用内静默失败）。

## 9. 附：架构要点（读源码所得，供复核）

- 热更新布局（`update/version_manager.py`）：`<base>/versions/<ver>/system/StudyCheck.exe`、`current.json`（指针，含 previous 与 fail_count）、`pending.json`（ok=true 为待激活，即 stage=ready）、`start_marker.json`、`user_data/`（与版本无关）、`updates/staging/`。连续 2 次启动失败（fail_count≥2）→ 自动回滚到 previous，坏版本目录改名 `<ver>.bad`；回滚时经 `services/user_data_snapshot.report_rollback_error` 上报一条错误事件，进本地 `user_data/data/telemetry_pending.json` 队列（dedup_key 按天+版本对）。
- 启动器（`client_launcher.py`）：先 `_note_previous_start_result`（残留标记记一次失败）、`mark_start_begin` 写标记，再 `_handoff_if_needed`（按 `startup_plan` 交接/回滚/继续），然后 `--self-check` 或 `web_main`。只有 `sys.frozen` 时才走热更新逻辑。
- `web_desktop_app.py` main()：单实例锁 → `startup_storage_check` → `prepare_first_run`（失败不阻断）→ `submission_store.init_db`（**无 try/except**，坏库必崩）→ 绑 127.0.0.1:8765 → `start_outbox_worker` → `auto_updater.start_background_worker()` → PlaybackController → **`_mark_hot_update_ready()`（清标记、fail_count 归零）** → 建 WebView2 窗口或 Edge 子进程。`_mark_hot_update_ready` 在窗口创建**之前**，所以“服务已监听”即算启动成功。
- 打包形态是 **PyInstaller onefile**：exe 启动后先解压到 `%TEMP%\_MEI*`，再起同名子进程跑真正的应用；杀进程必须杀子进程（或按名全杀）。
- 单实例锁是 Windows 命名互斥体（`storage/single_instance.py`，`CreateMutexW`）；拿不到锁时 `_notify_already_running()` 弹原生 MessageBox。
- 配置优先级（`storage/config_store.py`）：系统配置 `system/config/settings.json` 的 MANAGED_CONNECTION_KEYS（backend_base_url、backend_api_token、update_manifest_url）会覆盖用户配置；默认清单地址 `https://xn--0trse316ksta.top/updates/update_manifest.json`，默认后端 `https://xn--0trse316ksta.top/studycheck-api`。
- 隔离测试用的环境变量：`STUDYCHECK_USER_DATA_DIR` 覆盖 user_data，`STUDYCHECK_APP_BASE` 覆盖热更新 base。
- 遥测（`services/telemetry_sink.py`）：`report_event` 先入本地 pending 队列；`EVENT_TYPES = ("log", "crash", "video_error")`；`report_rollback_error` 发 event_type=`log`、payload kind=`auto_rollback`，dedup_key=`rollback-{source}-{from}-{to}-{YYYYMMDD}`。
