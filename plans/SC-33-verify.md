# SC-33 有效学习时长判定规则（服务端） · 核查表

> 负责人：黄恩琪｜优先级：P1｜复核人：verify-conclusions agent｜创建：2026-12-01｜结论核定：2026-12-01

| # | 验收标准（任务书原文） | 操作 | 证据 | 结论 | 复核人 | 日期 |
|---|---|---|---|---|---|---|
| 1 | 用 8 种模拟心跳序列测试（正常、挂机、后台、3 倍速、拖动、断网补传、重复观看、双开），每种的有效秒数与手算一致。 | `python -m pytest receiver -q -k timer`，核 8 组参数化 | `test_timer_decision_sc33.py` 13 项 OK（8 序列断言 + 手算值）；2026-12-01 R2-B3 接线 PASS、18 例专项通过、心跳复算缺陷已修复并精确复跑通过（`docs/evidence/SC-03/local-ci-rerun-20261201.md` 00 作业 `test_timer_session_reuse_keeps_effective_seconds` PASSED） | PASS | verify-conclusions agent | 2026-12-01 |
| 2 | 规则参数（120 秒、2.0 倍等）可在后台配置，修改有审计记录。 | 后台改参数 → 查审计表 | `DecisionParams` + `*.audit.jsonl` 审计在；无 admin/管理命令/页面（"后台"不存在；基线 PARTIAL→FAIL） | FAIL | verify-conclusions agent | 2026-12-01 |
| 3 | 学生端显示"今日有效时长"与服务端一致（误差 ≤ 5 秒）。 | 同学生同日两端取数对比 | 代码与单测层闭合（KI-08）；"真实客户端心跳—落库—教师端展示"端到端需真机矩阵复核（Gate 3 / Gate 5 联动） | BLOCKED | verify-conclusions agent | 2026-12-01 |

## 备注

- 本卡当前通过率：50.0%（进度报告 §二 总表）
- 验收原文出处：`sc_split/04_黄恩琪.md:11-14`（2026-11-21 项目任务书 第六部分）
- 2026-12-01 核定小结：PASS 1（#1 专项测试）/ FAIL 1（#2 后台配置）/ BLOCKED 1（#3 端到端）。
- 复核欠账（矩阵 R2-B3 备注）：SC-33 另需三行对照与幂等测试另行复核（`PROGRESS_R1_R2_R3_20261201.md` 记"三行对照无 1200 兜底"，该复核独立于本表，由主控/复核人执行）。
- 剩余动作：补后台配置入口；Gate 3/Gate 5 真机链路复核两端 ≤5 秒一致性。
