# SC-13-1 复核证据 · 断网不卡界面 + 联网 5 分钟内补报（2026-12-01）

- 复核人：SC-13 复核 worker（A2 组，只复核）
- 仓库：`D:\Dev\StudyCheck`，分支 `release/0.13.0`，HEAD `b423ccafbf523364aa011384e00d2d67401a6b77`
- 原结论：FAIL（未见 5 分钟定时器）→ **本次复核：BLOCKED**
- 依据文件：`源码工作区/v0714-independent-20261024/03_前端/services/telemetry_sink.py`

## 结论

定时补报机制与本地测试属实，但验收核心“联网后 5 分钟内补报成功（服务端计时）”没有任何真实服务端计时证据，按 PDF 口径铁律（没有原始证据不能 PASS）判 **BLOCKED**，不是 PASS。

## 查到的实现（已读源码）

- `telemetry_sink.py`：`start_periodic_flush(interval_seconds=300)`，默认 300 秒；daemon 线程，进程退出不阻塞；`_FLUSH_LOCK` + 线程存活检查保证单进程只一个定时器；`stop_periodic_flush(timeout=2.0)`；`periodic_flush_status()` 返回 running / interval_seconds / started_at / last_flush_at / last_flush_result / failures。
- 循环体 `_periodic_flush_loop`：`_FLUSH_STOP.wait(timeout=interval_seconds)`，到点调一次 `flush()`，异常只记数、不影响学生。
- 不卡界面：`report_event` / `report_feedback` 只本地入队（`enqueue` 写 `telemetry_pending.json`），不上网；网络只发生在 `flush()` / `_post()` 里；`flush()` 对 429/5xx/网络异常保留待发送；`startup_attach()` 启动时先 `flush()` 一次。
- 计时边界说明：首次补报在 wait 满一个间隔后才触发，即默认配置下首次在 t=300s（5 分钟边界值）；启动时那一次 flush 是即时的（`startup_attach`）。

## 实跑测试（本次独立跑，非引用旧输出）

脱离式运行器：`C:\Users\hong2\recheck-run.ps1`（v2），经 WMI `Win32_Process.Create` 脱离 SSH 拉起，
2026-12-01 10:54:46–10:55:42；日志 `C:\Users\hong2\recheck-20261201.log`。

```text
cwd: D:\Dev\StudyCheck\源码工作区\v0714-independent-20261024\03_前端
命令：D:\Dev\StudyCheck\.venv-studycheck\Scripts\python.exe -m pytest tests/test_telemetry_sink.py tests/test_feedback_bundle.py -v
结果：19 passed in 1.72s，退出码 0
```

19 项含定时相关：`test_periodic_flush_starts_runs_once_and_stops`、
`test_periodic_flush_invalid_interval`、`test_periodic_flush_failure_is_silent`，
以及开关相关 2 项（见 SC-13-4 证据）。

## 计时逻辑核查（本项关键）

`test_periodic_flush_starts_runs_once_and_stops`（已读测试源码）只用
`interval_seconds=0.1`：0.35s 内 flush ≥2 次、重复启动仍同一线程、停止后不再跑。
它证明的是“定时器会周期触发、单例、能停”，**没有**以下任何一项：

- 以默认 300s 跑满一个周期；
- 离线入队 → 恢复联网 → 真实服务端收到补报的端到端计时；
- 服务端计数变化。

后端 URL/令牌未配置（`plans/SC-13-verify.md` 亦承认“真实服务端补报计时仍需后端配置”），
本次无法补做真实计时。

## 剩余动作（外部条件）

1. 配置后端 URL 与令牌后，做一次真实断网 → 联网场景，服务端计数计时，确认断网期间事件在联网后 5 分钟内到达服务端；
2. 计时通过后由主控/复核方改判。

## 未碰

红级文件、生产服务与数据库、令牌：均未动；未提交 git；测试均 mock `_post` / 禁 socket，
未向服务端发任何真实请求。
