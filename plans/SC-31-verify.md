# SC-31 指标定义表 · 核查表

> 负责人：黄恩琪｜优先级：P1｜复核人：verify-conclusions agent｜创建：2026-12-01｜结论核定：2026-12-01

| # | 验收标准（任务书原文） | 操作 | 证据 | 结论 | 复核人 | 日期 |
|---|---|---|---|---|---|---|
| 1 | docs/metrics.md 列出每个指标的名称、定义、公式、分母、统计窗口、数据来源（表或字段）、所在页面、负责人 | 逐指标核 8 个字段是否齐 | `R1_R2_verify_matrix.md` R2-B4：6 指标 / 30 字段 PASS；`docs/metrics.md` 逐指标 8 字段核对一致、行号抽核全对 | PASS | verify-conclusions agent | 2026-12-01 |
| 2 | 至少覆盖：完成率 | `grep -n "完成率" docs/metrics.md` | `metrics.md:23-36` 与代码核对一致（`selectors.py:36`） | PASS | verify-conclusions agent | 2026-12-01 |
| 3 | 至少覆盖：有效时长 | `grep -n "有效时长" docs/metrics.md` | `metrics.md:69-81`，8 字段齐 | PASS | verify-conclusions agent | 2026-12-01 |
| 4 | 至少覆盖：按时率 | `grep -n "按时率" docs/metrics.md` | `metrics.md:40-65`；行号抽核全对（`on_time_rate:235`、阈值 `:94-95`） | PASS | verify-conclusions agent | 2026-12-01 |
| 5 | 至少覆盖：正确率 | `grep -n "正确率" 02_后端/docs/metrics.md` | `02_后端/docs/metrics.md` §4：正确率已定稿为**按题计数**口径；公式/分母/数据源/边界/消费方/反例齐全；逐题判分落库未实现但指标定义已覆盖 | PASS | WorkBuddy 主控 | 2026-12-01 |
| 6 | 至少覆盖：个人链路中的"剩余"和"风险" | `grep -n "剩余" docs/metrics.md; grep -n "风险" docs/metrics.md` | `metrics.md:105-123`（剩余）、`:127-157`（风险，含 7 参数阈值表） | PASS | verify-conclusions agent | 2026-12-01 |
| 7 | 冯思语用金标准数据逐个复算，全部一致 | 拿 SC-23 金标准数据逐指标复算，留对比表 | 复算未发生（依赖冯思语复核）；PDF 审计口径记 N/A（依赖他人复核） | N/A | verify-conclusions agent | 2026-12-01 |

## 备注

- 本卡当前通过率：91.7%（进度报告 §二 总表）
- 验收原文出处：`sc_split/04_黄恩琪.md:4-5`（2026-11-21 项目任务书 第六部分）
- 拆分说明：原文「至少覆盖：…、…」为并列项，逐项拆行。
- 2026-12-01 核定小结：PASS 6（#1~#6）/ N/A 1（#7 复算）。#5 由主控复核改 PASS：`02_后端/docs/metrics.md` 已入源码树并定义正确率按题计数口径；实现层仍不展示/不落库，不构成指标定义卡 FAIL。
- 剩余动作：安排冯思语金标准复算并留对比表；若未来实现逐题判分，须复用 metrics.md 口径。
