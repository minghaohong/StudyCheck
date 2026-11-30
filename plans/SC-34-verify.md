# SC-34 研发错误看板页面 · 核查表

> 负责人：黄恩琪｜优先级：P1｜复核人：verify-conclusions agent｜创建：2026-12-01｜结论核定：2026-12-01

| # | 验收标准（任务书原文） | 操作 | 证据 | 结论 | 复核人 | 日期 |
|---|---|---|---|---|---|---|
| 1 | 按版本展示错误率 | 看板页面截图 + 后端聚合 SQL | `error_analytics.py:378 _version_rates` + 测试断言（0.12.0=1.0 / 0.12.1=5/50），17 测试实跑 | PASS | verify-conclusions agent | 2026-12-01 |
| 2 | 按版本展示 Top10 指纹 | 同上 | `error_analytics.py:441` 截 10 条 + 测试断言 | PASS | verify-conclusions agent | 2026-12-01 |
| 3 | 按版本展示趋势 | 同上（时间序列图） | 双轴趋势实现 + 测试断言 | PASS | verify-conclusions agent | 2026-12-01 |
| 4 | 按版本展示受影响学生数 | 同上 | `_distinct(student_id)` + 页面区块断言（实测 affected_students=42） | PASS | verify-conclusions agent | 2026-12-01 |
| 5 | 灰度期间能回答"新版本错误率是否高于旧版本" | 造灰度数据，按页面结论复述 | `compare_versions()` 能力在；无灰度真实数据、页面需手工 `?a=&b=` 带参（基线 PARTIAL→FAIL） | FAIL | verify-conclusions agent | 2026-12-01 |

## 备注

- 本卡当前通过率：80.0%（进度报告 §二 总表）
- 验收原文出处：`sc_split/04_黄恩琪.md:30-31`（2026-11-21 项目任务书 第六部分）
- 拆分说明：原文「按版本展示错误率、Top10 指纹和趋势、受影响学生数」为并列宾语，逐项拆行。
- 2026-12-01 核定小结：PASS 4（#1~#4 展示层四项）/ FAIL 1（#5 灰度）。
- 口径注记（PDF SC-34-1）：PDF 验收行"在 SC-04 数据之上做看板"判 FAIL——看板仍读造数据 fixture（`ERROR_FIXTURE_PATH`），非 SC-04 真实入库数据；该行不在本表行内，缺口单列于此。
- 口径注记（任务特别口径）：五分钟端到端真实触发（触发→回传→聚合→看板 ≤5 分钟）未发生，本卡不 claim 该项 PASS——#1~#4 仅为展示层单测证据；#5 灰度判 FAIL。Gate 5 本地链路 PASS：真实 HTTP telemetry 投递 0.470s 可见（ClientEvent/H2 聚合）+ 教师只读路由 200/JSON（`docs/evidence/SC-34/dashboard-visibility-20261201.md`）；教师浏览器 GUI BLOCKED。
- H2 fixture 已契约化修正：修正前 27 组 / 7 个整组消失（`docs/evidence/SC-WITNESS/H2_recompute.md` 独立复算）；修正后 **34 组 / 0 个整组消失**（`docs/evidence/SC-34/h2-fixture-corrected-20261201.md`，26 passed）。证据链风险解除。
- 剩余动作：接测试服/生产真实数据；灰度真链路计时证据（Gate 5）+ 默认配对。
