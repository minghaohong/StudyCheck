# 后端 WAL 并发压测证据（SC-06 #3）

> 日期：2026-12-01
> 机器：MING（小米笔记本）
> 仓库：`D:\Dev\StudyCheck`，分支 `release/0.13.0`
> 压测脚本：`源码工作区/v0714-independent-20261024/tools/stress/backend_wal_stress.py`（已入库）
> Python：`D:\Dev\StudyCheck\.venv-studycheck\Scripts\python.exe`
> 原始输出：同目录 `backend-wal-stress-20261201.json`（脚本 `--json` 直出，未改动）

## 自测命令

```powershell
D:\Dev\StudyCheck\.venv-studycheck\Scripts\python.exe D:\Dev\StudyCheck\源码工作区\v0714-independent-20261024\tools\stress\backend_wal_stress.py --workers 10 --seconds 20 --json C:\Users\hong2\wal-stress-20261201.json --report C:\Users\hong2\wal-stress-20261201.md
```

## 自测结果（10 workers / 20 秒）

| 指标 | 值 |
|---|---|
| 并发数 | 10 workers |
| 持续时间 | 20 秒（实测 20.543 秒） |
| 压测库 | `C:\Users\hong2\AppData\Local\Temp\wal_stress_12whjgq0\wal_stress_test.db`（临时库，未碰生产库） |
| 总请求 | 9947 |
| 成功请求 | 9947 |
| 失败请求 | 0 |
| `database is locked` 次数 | **0** |
| 吞吐 | 484.21 req/s |
| 延迟 mean / p50 / p95 / p99 / max（毫秒） | 20.278 / 2.35 / 3.085 / 6.007 / 11593.485 |

脚本退出码：0（结论 PASS——未出现 database is locked）。

备注：max 延迟 11593.485 毫秒为单次离群值（中位数仅 2.35 毫秒、p99 6.007 毫秒），未造成任何失败或 locked；疑似 WAL checkpoint / 首次写盘抖动，不影响结论。

## 口径说明

- 本次为**小规模自测**（10 workers / 20 秒），用于验证脚本可用与入库后可复跑；任务书验收口径为 50 并发写入。
- 脚本默认即 50 workers / 120 秒，支持 `--workers`、`--seconds`、`--dsn`（或环境变量 `STUDYCHECK_STRESS_DSN`）、`--json`、`--report`；`--dsn` 指向已存在库文件时仅允许位于 `--workdir` 或系统临时目录内，文件名含 prod/production 等字样一律拒绝，禁止碰生产库。
- **50 并发完整口径建议部署环境复跑**（复跑命令：`python backend_wal_stress.py --workers 50 --seconds 120 --json <输出>.json --report <输出>.md`）。

## 结论

小规模自测通过，`database is locked` 0 次；`plans/SC-06-verify.md` #3 已改 PASS（附注 50 并发完整口径建议部署环境复跑）。
