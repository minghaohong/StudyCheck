# SC-12 证据：#4 启动耗时前后对比（2026-12-01）

> 卡：`plans/SC-12-verify.md`（客户端统一日志与崩溃捕获）
> 任务：补 #4 缺口——启动耗时增加不超过 100ms，附测量方法和数据。
> 结论：**#4 PASS**。其余 #1/#2/#3/#5 维持 PASS（复跑确认）。

## 改了什么文件

- **源码：无改动。** `setup_logging()` 接入启动序列已由 R3 完成并提交：
  `desktop_app.py: main()` 与 `web_desktop_app.py: main()` 开头均调
  `app_logging.setup_logging()` + `app_logging.install_all_hooks()`，
  在任何业务初始化之前。核查卡上“未接入启动序列”一句已过时。
- **新增（证据与方法）：**
  - `docs/evidence/SC-12/bench_startup_logging.py`（前后对比基准脚本）
  - `docs/evidence/SC-12/sc12-startup-overhead-20261201.md`（本文件）

## 测量方法（#4 前后对比）

- “without”：全新子进程，import `app_logging` + main()  import 的启动模块，
  跑启动前缀（`startup_storage_check.ensure_startup_storage_ready()`），
  不调 `setup_logging()`。
- “with”：同一前缀，但先调 `app_logging.setup_logging()`（与 main() 完全一致）。
- 各跑 5 次取中位数；`delta = 中位数(with) - 中位数(without)`，须 < 0.100s。
- 日志写临时目录，不碰真实 `studycheck.log`。每次全新子进程，
  避开 import 缓存与 `setup_logging()` 幂等捷径。
- 运行目录：`源码工作区/v0714-independent-20261024/03_前端`，
  Python：`D:\Dev\StudyCheck\.venv-studycheck\Scripts\python.exe`。

## 原始输出（2026-12-01 08:4x，命令退出码 0）

命令：

```text
D:\Dev\StudyCheck\.venv-studycheck\Scripts\python.exe C:\Users\hong2\bench_startup_logging.py
```

输出：

```text
without[0] prefix_seconds=0.078241
without[1] prefix_seconds=0.062962
without[2] prefix_seconds=0.063402
without[3] prefix_seconds=0.056385
without[4] prefix_seconds=0.054654
with[0]    prefix_seconds=0.056303 setup_seconds=0.000650
with[1]    prefix_seconds=0.058958 setup_seconds=0.000530
with[2]    prefix_seconds=0.062897 setup_seconds=0.000481
with[3]    prefix_seconds=0.057502 setup_seconds=0.000479
with[4]    prefix_seconds=0.056642 setup_seconds=0.000557
median without: 0.062962s
median with:    0.057502s
median setup_logging() alone: 0.000530s
delta (startup increase): -0.005460s
limit: 0.100s -> PASS
```

解读：

- `setup_logging()` 本身中位数 **0.000530s（0.53ms）**，最大值 0.000650s，
  远低于 100ms 上限。这就是接入启动序列带来的增量成本。
- 全前缀前后对比：中位数 without 0.062962s / with 0.057502s，
  delta **-0.005460s**（负值）。这是测量噪声（单次波动约 ±5ms，
  远大于 0.53ms 的信号），说明接入后启动耗时**无可测增加**。
- 结论：启动耗时增加 < 100ms，**PASS**。

## 相关测试复跑（确认 #1/#2/#3 未回归）

命令（cwd 必须是 03_前端，否则 services 导入失败）：

```text
D:\Dev\StudyCheck\.venv-studycheck\Scripts\python.exe -m pytest tests/test_app_logging.py -q
```

原始输出：

```text
............                                                             [100%]
12 passed in 0.36s
```

退出码 0。12 项全过，含 `test_setup_time_is_measured_and_below_100ms`、
脱敏 5 类、轮转、异常钩子等。

## 各条目改前 / 改后

| # | 改前 | 改后 | 依据 |
|---|---|---|---|
| 1 | PASS | PASS | 12 例全过（上） |
| 2 | PASS | PASS | 12 例全过（轮转测试在内） |
| 3 | PASS | PASS | 12 例全过（脱敏测试在内） |
| 4 | FAIL（无前后对比） | **PASS** | 本文件前后对比：delta -0.005460s，setup 0.53ms，均 < 100ms |
| 5 | PASS | PASS | 未改日志路径常量（本次无源码改动） |

卡通过率：4/5（80%）→ **5/5（100%）**。

## 未做完 / BLOCKED

无。SC-12 本卡 5 项全部 PASS。无红级文件改动，无需主控落盘。
