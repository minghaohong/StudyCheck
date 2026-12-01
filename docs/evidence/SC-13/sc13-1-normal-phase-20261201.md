# SC-13-1 正常相位实测证据 · 联网后到达时间分布（2026-12-01）

- 任务：SC-13-1 正常相位实测（只测、不改判、不改代码）
- 仓库：`D:\Dev\StudyCheck`，分支 `release/0.13.0`，HEAD `b423cca`
- 时间：2026-12-01 21:11:30–21:26:30（CST），驱动总耗时约 15 分钟
- 结论：**不改判。SC-13-1 仍 BLOCKED。**本证据只证明正常相位下到达时间服从定时器相位余量，不构成对“5 分钟内是否含 300s 边界”的判定；边界口径等铭浩裁定。

## 背景：最坏相位 vs 正常相位

- 最坏相位（此前 `sc13-1.py`，17:06–17:12 实跑）：定时器在联网时刻才启动，首次补报等满整间隔才触发，到达 300.06s（`last_flush_at` 计）/ 300.1s（5s 粒度 poll 计），驱动 `delta <= 300` 断言 EXIT=1。评估文件已记入 `plans/SC-13-verify.md` #1。
- 正常相位（本次）：真实使用中定时器通常在联网前早已在跑（应用启动时启动），且 `startup_attach()` 启动时还会立即补传一次。联网时刻落在 300s 间隔的某个相位，到达时间 = 到下一拍的余量，理论上在 0–300s 均匀分布。

## 实测设计（驱动 `tmp/eval-20261201/sc13-1-normal.py`，v3）

复用最坏相位驱动的模式，改一处关键顺序：**定时器先启动，再断网、再联网**。

- 同一个定时器、连续 3 轮，每轮断网入队 3 条新事件（`eval-normal-r{R}-1..3`），断网等待不同时长后再联网，落在不同相位：
  - R1 离线等 60s → 联网时 timer_age 62.1s → 预期到达 ~237.9s
  - R2 离线等 150s → 联网时 timer_age 452.4s → 预期到达 ~147.6s
  - R3 离线等 240s → 联网时 timer_age 842.6s → 预期到达 ~57.4s
- 到达判定：服务端 sqlite `telemetry_clientevent` 里出现本轮 3 条自有 payload（`LIKE '%eval-normal-r{R}-%'`），2s 粒度 poll；同时记录 `periodic_flush_status().last_flush_at` 算出的精确到达时间 `delta_exact`（`last_flush_at - 联网时刻`）。
- 环境：本地 Django 测试后端 `http://127.0.0.1:18001`（临时库 `tmp/eval-20261201/django-test.sqlite3`，评估专用令牌，与 `sc13-1.py` 相同）；断网用死端口 `http://127.0.0.1:9` 模拟；客户端 user-data 目录 `tmp/eval-20261201/user-data-sc13-normal`；Python `D:\Dev\StudyCheck\.venv-studycheck\Scripts\python.exe`（3.14.10）；脱离式运行（WMI `Win32_Process.Create` 拉起 `run-sc13-1-normal.ps1`，PID 见 `launch-sc13-1-normal.txt`）。
- 启动时等价处理：驱动调 `flush()` 而不用 `startup_attach()`——空队列上两者 observable 效果相同（sent=0），而 `startup_attach()` 会装 `app_logging` 崩溃钩子，驱动中途出错会在队列里多写一条 `crash` 事件（v1/v2 已实证，见下“中途波折”）。

## 实测结果：3 轮全部在下一拍到达

| 轮 | 联网时刻 | timer_age | 预期到达 | 实测 delta_exact | 实测 delta_poll | 服务端 |
|---|---|---|---|---|---|---|
| R1 | 21:12:32 | 62.1s | ~237.9s | **237.97s** | 238.2s | 3/3，计数 35→38 |
| R2 | 21:19:02 | 452.4s | ~147.6s | **147.69s** | 148.2s | 3/3，计数 38→41 |
| R3 | 21:25:32 | 842.6s | ~57.4s | **57.49s** | 58.1s | 3/3，计数 41→44 |

- 驱动退出码：**EXIT=0**（`sc13-1-normal.exit.txt`）；每轮 `last_flush_result={'sent': 3, 'left': 0, 'batches': 1}`，`failures: 0`。
- 三拍时刻：21:16:30 / 21:21:30 / 21:26:30，间隔正好 300s（`started_at` 1796130690.28，末拍 `last_flush_at` 1796131590.38，即 +900.10s）。
- 分布读数：3 个样本 237.97 / 147.69 / 57.49，均值 147.72s；每轮实测与相位预测值误差 ≤0.1s，证明到达时间就是定时器相位余量。**n=3 只能证明“随相位变化、覆盖高中低三段”，不能证明均匀分布**——均匀是理论推断，不是本次实测的统计结论。
- 与最坏相位对照：最坏 300.06s vs 正常 57–238s；同一机制，相位不同结果就不同。最坏相位仍是 300.06s，未被本次结果推翻或覆盖。

## 独立复核：服务端数据库直接验

事后把 `django-test.sqlite3` + `django-test.sqlite3-wal` 一起拷回 VM 只读查询（注意：只拷主文件会丢 WAL 里的新行——本次主文件停在 20:54，9 条新行全在 135,992 字节的 WAL 里）：

- 总行数 44；自有 `eval-normal-r*` 行 9 条（id 36–44）：
  - R1：id 36–38，`created_at` 2026-12-01 13:16:30.30–.31 UTC（= 21:16:30 CST）
  - R2：id 39–41，`created_at` 13:21:30.34 UTC（= 21:21:30 CST）
  - R3：id 42–44，`created_at` 13:26:30.37 UTC（= 21:26:30 CST）
- 每批 3 条的服务端落库时刻与驱动日志的 ARRIVED 时刻逐秒一致；总计数 35→44 只涨了我这 9 条，本次运行期间无他人写入。

## 中途波折（均已处理，如实记录）

1. **v1 假到达（20:51）**：到达判定用原始 `COUNT(*)`，并行另一 worker 向共享临时库突发写入 31 条外来 `crash` 行（student `S-1`，`D:\app\main.py` ZeroDivisionError，20:51:30–32），poll 误判为到达；随后驱动在 `last_flush_at=None` 格式化上抛错退出（当时根本还没到第一拍）。教训已修进 v3：到达改按自有 payload 匹配，`last_flush_at` 增加最多 5s 等待 + `n/a` 兜底。
2. **v1/v2 队列污染**：驱动调 `startup_attach()`，其装的崩溃钩子把两次中途出错本身各写成 1 条 `crash` 事件进 pending 队列，导致下一轮 `left==3` 断言失败。v3 改调等价的 `flush()`，并在启动时逐条核对、清理仅属于自己的残留（v3 首跑清理 8 条：6 条 `eval-normal-r1-*` + 2 条 `crash`；第二跑清理 3 条）；非自有内容则拒绝动手（exit 2）。
3. **v3 首跑 R1 失败（21:00–21:07）**：定时器第一拍 21:06:01 正常触发，但临时 Django 在该时刻已不可达，`last_flush_result={'sent': 0, 'left': 3}`（事件保留，未丢失），320s 截止后 EXIT=1。随后查到当时 MING 上两个 runserver 进程均已消失（20:57 刚重启过，21:07 查无 `python.exe`；机器未重启，`LastBootUpTime` 2026-11-29 19:06:12）。另有并行 worker 在同一时段也重启过 Django（21:10 查到两个 runserver 进程 PID 60512 / 24624，共享同一 sqlite 文件）。共享临时后端不稳定是实测环境风险，已用 20s 间隔看门狗（`watchdog-sc13-1-normal.ps1`，25 分钟自限，发现 Django 挂了就重启，最多 5 次）护住第二跑；第二跑期间看门狗 0 次重启。
4. **Django 曾两次重复启动**：20:57 与 21:10 各发现两个 `runserver 127.0.0.1:18001` 进程并存（Windows `allow_reuse_address` 下可重复绑定）。两者共用同一 sqlite 文件，本次测量不受影响，但属于共享环境隐患，记在这里。

## 完整原始输出（`sc13-1-normal.stdout.log` 全文，35 行）

```text
[21:11:30] SC-13-1 NORMAL phase live run start; django=http://127.0.0.1:18001
[21:11:30] preflight: django http://127.0.0.1:18001/login/ -> HTTP 200
[21:11:30]   stale pending: kind=log msg='eval-normal-r1-1' assignment='eval-sc13-1-normal'
[21:11:30]   stale pending: kind=log msg='eval-normal-r1-2' assignment='eval-sc13-1-normal'
[21:11:30]   stale pending: kind=log msg='eval-normal-r1-3' assignment='eval-sc13-1-normal'
[21:11:30] cleaned 3 stale pending item(s) from aborted runs
[21:11:30] server ClientEvent count before: 35 (shared DB; arrival is payload-matched, not count-based)
[21:11:30] startup immediate flush() (startup_attach equivalent on empty queue) -> {'sent': 0, 'left': 0, 'batches': 0}
[21:11:30] start_periodic_flush() -> {'running': True, 'interval_seconds': 300.0, 'started_at': 1796130690.2786045, 'last_flush_at': None, 'last_flush_result': None, 'failures': 0}
[21:11:30] timer started at wall 21:11:30; rounds will go offline->online at different timer phases
[21:11:30] --- Round 1: offline wait 60s; server count before: 35
[21:11:30]   R1 offline: backend_base_url -> dead port
[21:11:32]   R1 flush() while offline -> {'sent': 0, 'left': 3, 'batches': 1}
[21:12:32]   R1 ONLINE at wall 21:12:32 timer_age=62.1s phase=62.1s expected delta to next tick ~237.9s
[21:16:30]   R1 ARRIVED: 3 events on server delta_poll=238.2s delta_exact(last_flush_at)=237.97s (expected ~237.9s) last_flush_result={'sent': 3, 'left': 0, 'batches': 1}
[21:16:30]   R1 own events on server=3/3; total server count=38 (was 35)
[21:16:30] --- Round 2: offline wait 150s; server count before: 38
[21:16:30]   R2 offline: backend_base_url -> dead port
[21:16:32]   R2 flush() while offline -> {'sent': 0, 'left': 3, 'batches': 1}
[21:19:02]   R2 ONLINE at wall 21:19:02 timer_age=452.4s phase=152.4s expected delta to next tick ~147.6s
[21:21:30]   R2 ARRIVED: 3 events on server delta_poll=148.2s delta_exact(last_flush_at)=147.69s (expected ~147.6s) last_flush_result={'sent': 3, 'left': 0, 'batches': 1}
[21:21:30]   R2 own events on server=3/3; total server count=41 (was 38)
[21:21:30] --- Round 3: offline wait 240s; server count before: 41
[21:21:30]   R3 offline: backend_base_url -> dead port
[21:21:32]   R3 flush() while offline -> {'sent': 0, 'left': 3, 'batches': 1}
[21:25:32]   R3 ONLINE at wall 21:25:32 timer_age=842.6s phase=242.6s expected delta to next tick ~57.4s
[21:26:30]   R3 ARRIVED: 3 events on server delta_poll=58.1s delta_exact(last_flush_at)=57.49s (expected ~57.4s) last_flush_result={'sent': 3, 'left': 0, 'batches': 1}
[21:26:30]   R3 own events on server=3/3; total server count=44 (was 41)
[21:26:30] stop_periodic_flush() -> {'running': False, 'interval_seconds': 300.0, 'started_at': 1796130690.2786045, 'last_flush_at': 1796131590.3796723, 'last_flush_result': {'sent': 3, 'left': 0, 'batches': 1}, 'failures': 0}
[21:26:30] SUMMARY (seconds from going online to server arrival):
[21:26:30]   round 1: offline_wait=60 timer_age=62.1 expected~237.9 delta_poll=238.2 delta_exact=237.97
[21:26:30]   round 2: offline_wait=150 timer_age=452.4 expected~147.6 delta_poll=148.2 delta_exact=147.69
[21:26:30]   round 3: offline_wait=240 timer_age=842.6 expected~57.4 delta_poll=58.1 delta_exact=57.49
[21:26:30] final server count=44 (was 35)
[21:26:30] NORMAL-PHASE RUN: all 3 rounds arrived at the next timer tick. No claim made about the 300s boundary wording; SC-13-1 stays BLOCKED.
```

退出码文件 `sc13-1-normal.exit.txt`：`EXIT-sc13-1-normal=0`。

## 未碰

红级文件、生产服务与数据库、令牌：均未动；未提交 git；未改任何代码（只新增评估驱动与证据文件）。临时 Django 与临时库是评估专用（`tmp/eval-20261201/`），与生产无关。

## 相关文件（MING 完整路径）

- 证据本文：`D:\Dev\StudyCheck\docs\evidence\SC-13\sc13-1-normal-phase-20261201.md`
- 正常相位驱动 v3：`D:\Dev\StudyCheck\tmp\eval-20261201\sc13-1-normal.py`
- 运行器：`D:\Dev\StudyCheck\tmp\eval-20261201\run-sc13-1-normal.ps1`
- 原始日志：`D:\Dev\StudyCheck\tmp\eval-20261201\sc13-1-normal.stdout.log` / `sc13-1-normal.log` / `sc13-1-normal.exit.txt`
- 看门狗：`D:\Dev\StudyCheck\tmp\eval-20261201\watchdog-sc13-1-normal.ps1`（已自限退出）及 `sc13-1-normal-watchdog.log`
- 最坏相位对照：`D:\Dev\StudyCheck\tmp\eval-20261201\sc13-1.py` 与 `sc13-1.stdout.log`（300.06s，EXIT=1）
