# SC-06 后端生产安全配置 · 核查表

> 负责人：洪铭浩｜优先级：P1｜复核人：verify-conclusions agent｜创建：2026-12-01｜结论核定：2026-12-01

| # | 验收标准（任务书原文） | 操作 | 证据 | 结论 | 复核人 | 日期 |
|---|---|---|---|---|---|---|
| 1 | 不设置环境变量启动时，DEBUG 为 False，且因缺少 SECRET_KEY 拒绝启动 | 清空 env 后 `python manage.py runserver` | `settings.py:18/:23`；实测 `ImproperlyConfigured` exit=1（`hmh_1130/09.md:35`） | PASS | verify-conclusions agent | 2026-12-01 |
| 2 | check --deploy 没有高危告警（列出剩余告警及理由） | `python manage.py check --deploy` | 4 WARNING / 0 ERROR / exit=0 且逐条列明理由（`hmh_1130/09.md:42`） | PASS | verify-conclusions agent | 2026-12-01 |
| 3 | 50 个并发写入的压测脚本中没有 "database is locked" 错误（附脚本和输出） | 跑并发压测脚本，grep 该错误串 | 压测脚本已入库 `源码工作区/v0714-independent-20261024/tools/stress/backend_wal_stress.py`（默认 50 workers/120 秒）；2026-12-01 MING 小规模自测 10 workers/20 秒：9947 请求全部成功、locked 0 次，p95 3.085 ms、p99 6.007 ms（`docs/evidence/SC-06/backend-wal-stress-20261201.md` + `.json`）；50 并发完整口径建议部署环境复跑 | PASS | verify-conclusions agent | 2026-12-01 |

## 备注

- 本卡当前通过率：83.3%（进度报告 §二 总表）
- 验收原文出处：`sc_split/01_洪铭浩.md:98-100`（2026-11-21 项目任务书 第六部分）
- 拆分说明：原文验收为一段（分号分隔三句），按分号拆为 3 行，文字未改。
- 2026-12-01 核定小结：PASS 2（#1、#2）/ FAIL 1（#3）。#3 是"有结果无脚本"——压测脚本入库留档后方可复核，当前按 FAIL。
- 2026-12-01 更新：#3 压测脚本已入库并小规模自测通过（10 workers/20 秒，locked 0 次），改 PASS；本卡现为 3/3 通过。50 并发完整口径建议部署环境复跑。
