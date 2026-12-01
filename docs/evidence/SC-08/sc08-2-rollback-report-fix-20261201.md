# SC-08-2 回退上报缺口修复（2026-12-01）

## 结论

**PASS（本地冻结复现验证通过）。** 根因已定位并修复；0.12.1 内联回滚上报已接线，随当前 HEAD 的构建出货。

## 根因（定位过程）

- Gate 4 R3：回退成功（current 0.13.0→0.12.1，`0.13.0.bad` 已建）但遥测队列只有 4 条 crash 事件，**没有 auto_rollback 事件**；脱离应用直接调 `report_rollback_error` 可入队；非冻结模拟（unfrozen Python 进程）上报成功。
- 诊断：在 `_notify_rollback` 加 `launcher.log` 留痕后重建 exe，用 2 秒轮询复现（repro7）：
  - 修复前：父进程回退后约 2 秒退出，**无 launcher.log、无队列、无交接子进程、无新 marker**；`parent.err` 留下一行：
    `ERROR: C:\Users\hong2\sc08-repro7\base\versions\0.13.0\system\StudyCheck.exe appears to have been moved or deleted since this application was launched. Continouation from this state is impossible. Exiting now.`
  - 机制：`rollback()` 把运行中 exe 所在的 `versions/0.13.0` 改名成 `0.13.0.bad`；PyInstaller onefile 的 bootloader 在 exe 被挪走后，下一次从 PYZ 懒加载新模块就直接杀掉进程。`_notify_rollback` 的懒加载（`from services import user_data_snapshot`）正好发生在改名之后，进程在 import 处被杀，上报代码根本跑不到；`mark_start_begin`、交接也都没跑到。
  - 已排除：stale exe（0.13.0 包构建于 12:28，晚于接线提交 ad15eda 05:20 约 7 小时）、缺模块（PYZ 3870 模块全在，`services.user_data_snapshot` / `services.telemetry_sink` / `update.version_manager` 均在）、BOM 指针（复现脚本已改无 BOM 写）、僵尸进程干扰（轮询确认回退时只有父进程在跑）。

## 改动（只动 2 个文件，`源码工作区\v0714-independent-20261024\03_前端`）

### 1. `update/version_manager.py`（HEAD 741 行 → 810 行）

- 新增 `_rollback_target(base)`（402 行）：与 `rollback()` 的前置判定完全一致，返回 `(from_version, to_version)`，无目标返回 None，供上报先行时复用。
- `_notify_rollback` docstring（436 行起）：加“调用顺序铁律：必须在 `rollback()` 之前调用”，写明 bootloader 杀进程机制与实证。
- `record_start_result` 回滚分支（约 507–530 行）：先 `_rollback_target` → 无目标直接返回 `stay/no_previous_version`；再 `_notify_rollback`；最后 `rollback()`。原 `except (NothingToRollbackError, VersionNotFoundError) → stay` 保留（仅作竞态兜底）。
- `startup_plan` 回滚分支（约 654–678 行）：同款先上报、再回滚；无目标时返回 `rollback_unavailable`（原行为不变）。

核心就是一句话：**先上报、再回滚**。上报发生在改名之前，exe 路径完好，懒加载能正常跑；改名之后父进程只做已加载模块的事（`mark_start_begin`、`startup_plan`、`Popen` 交接），不再触发新的 PYZ 加载，bootloader 不会再杀进程。

### 2. `tests/test_user_data_snapshot.py`（新增 4 个测试）

- `test_inline_rollback_reports_through_real_sink`：两次 `record_start_result` → 真实队列 1 条 `log`/`auto_rollback`（0.13.0→0.12.1）。锁住 0.12.1 内联回滚的真实上报链。
- `test_startup_plan_rollback_reports_through_real_sink`：fail_count=2 → `startup_plan` 回滚，真实队列 1 条 + `launcher.log` 含 `rollback notify reported: 0.13.0 -> 0.12.1`。
- `test_rollback_notifies_before_renaming_bad_version`：spy 断言 `record_start_result` 内的调用顺序为 `["notify", "rollback"]`。
- `test_startup_plan_notifies_before_renaming_bad_version`：同上，`startup_plan` 分支。

## 验证（命令原文 + 退出码 + 关键输出）

### 单元测试（MING，venv python 3.14.10）

命令：

```cmd
set PYTHONPATH=D:\Dev\StudyCheck\源码工作区\v0714-independent-20261024\03_前端 & D:\Dev\StudyCheck\.venv-studycheck\Scripts\python.exe -m pytest D:\Dev\StudyCheck\源码工作区\v0714-independent-20261024\03_前端\tests\test_user_data_snapshot.py -q
```

退出码 0，关键输出：`17 passed in 0.73s`（13 个原有 + 4 个新增）。

命令：

```cmd
set PYTHONPATH=D:\Dev\StudyCheck\源码工作区\v0714-independent-20261024\03_前端 & D:\Dev\StudyCheck\.venv-studycheck\Scripts\python.exe -m pytest D:\Dev\StudyCheck\源码工作区\v0714-independent-20261024\03_前端\tests\test_self_repair_and_version_takeover.py -q
```

退出码 0，关键输出：`33 passed in 0.93s`（无回归）。

### 构建（MING，`C:\Users\hong2\sc08-build.ps1`，目标 `C:\Users\hong2\sc08-build\StudyCheck`，未碰 release 安装包目录）

- `BUILD_EXITCODE 0 2026-12-01 20:13:48`
- `EXE OK len=145751002 mtime=12/01/2026 20:13:43`
- `SHA256 D073F304D6EFAB22075EB8864471C050838DFB5C5D49644781E6F53E16019011`
- PYZ 校验：`update.version_manager _append_launcher_log YES`（3872 模块）

### 冻结复现（MING，`C:\Users\hong2\sc08-repro7.ps1`，新 exe）

场景：`C:\Users\hong2\sc08-repro7\base`，两份新 exe 分别放在 `versions/0.13.0/system/` 与 `versions/0.12.1/system/`；`current.json` 为 0.13.0 / fail_count=1 / previous=0.12.1；残留 `start_marker.json` 0.13.0；`homework.db` 为 4096 零字节（启动即崩溃）；2 秒轮询 + stderr 捕获。WMI 拉起返回 0。

关键输出（`C:\Users\hong2\sc08-repro7\repro7.log`，2026-12-01 20:14:14–20:14:23）：

- 回退：`current.json after: version 0.12.1, rolled_back_from 0.13.0, fail_count 0, activated_at 2026-12-01T20:14:18+0800`；`versions dir: 0.12.1`、`versions dir: 0.13.0.bad`
- `launcher.log: 2026-12-01T20:14:18+0800 rollback notify reported: 0.13.0 -> 0.12.1 reason=start_failed_twice rollback-start_failed_twice-0.13.0-0.12.1-20261201`
- 队列：`QUEUE after parent exit: total=1`，`event type=log kind=auto_rollback dedup=rollback-start_failed_twice-0.13.0-0.12.1-20261201`；杀掉交接子进程后复查 `QUEUE final: total=1`（同一条，无重复、无多余 crash 事件）
- marker：重打为 0.12.1（`mark_start_begin` 跑到了）；父进程正常退出，`parent.err` 为空（无 bootloader 击杀）；交接子进程正常拉起（PID 41464，后被复现脚本杀掉，无残留）

与修复前（同脚本、旧 exe，20:05:30）逐项对比：回退 ✓（前后一致）、`launcher.log` 从 ABSENT → 有 reported 行、队列从不存在 → 1 条 auto_rollback、marker 从消失 → 重打 0.12.1、交接子进程从无 → 正常拉起、parent.err 从 bootloader 击杀报错 → 为空。

### 发布物未动

- 安装包 SHA256 仍为 `057022cc919eea9988b4ff8b5f00ab3eaa2d446c15e6a115fec077669e44f419`，便携包仍为 `410a8c00898b12026e1f2dfb88a3b8f57aaa25a5d17ca5011dc0d0368b685efd`（与 Gate 4 一致）。
- `git status` 中本轮只改了上述 2 个文件（其余改动为其他并行任务既有，未碰）。

## 关于 0.12.1 内联回滚

- HEAD 的 `record_start_result` 本来就调 `_notify_rollback`；本轮把调用点挪到改名之前后，0.12.1 内联回滚（以及 `startup_plan` 回滚）都会先上报、再改名。
- 但已出货的 0.12.1 二进制早于这套接线，自身无法上报——这是二进制版本问题，不是代码问题；修复随当前 HEAD 的构建出货（0.13.0 及之后）。

## 未动 / 待办

- 未碰 4 条附带缺陷（僵尸进程、平装升级 previous={} 回退无目标、`--self-check` marker 虚增 fail_count、staging 快照未落盘、.bad 隔离存活期）；未碰红级文件；未提交 git；未动生产；R5 仍 NOT RUN（需铭浩授权）。
- 观察（未修）：`version_manager.read_json` 不容忍 UTF-8 BOM，带 BOM 的 `current.json` 会被当成空指针——复现脚本已规避，生产文件正常写入无 BOM。
