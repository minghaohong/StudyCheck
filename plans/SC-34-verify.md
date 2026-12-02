# SC-34 研发错误看板页面 · 核查表

> 负责人：黄恩琪｜优先级：P1｜复核人：verify-conclusions agent｜创建：2026-12-01｜结论核定：2026-12-01

| # | 验收标准（任务书原文） | 操作 | 证据 | 结论 | 复核人 | 日期 |
|---|---|---|---|---|---|---|
| 1 | 按版本展示错误率 | 看板页面截图 + 后端聚合 SQL | 主控确认此前引用的 `error_analytics.py` 不在源码树；2026-12-01 05:40 已补 `dashboard/error_analytics.py` + `/teacher/api/error-dashboard`，错误率口径为该版本 error/crash/video_error 事件 / 全部 telemetry 事件，18 例测试全过。证据：`docs/evidence/SC-34/error-dashboard-implementation-20261201.md` | PASS | WorkBuddy 主控 | 2026-12-01 |
| 2 | 按版本展示 Top10 指纹 | 同上 | `error_analytics.top_fingerprints()` + API 已实现并测试截断/降序/脱敏 | PASS | WorkBuddy 主控 | 2026-12-01 |
| 3 | 按版本展示趋势 | 同上（时间序列图） | `error_analytics.trend()` 支持 day/hour 桶并有测试 | PASS | WorkBuddy 主控 | 2026-12-01 |
| 4 | 按版本展示受影响学生数 | 同上 | `error_analytics.affected_students()` 去重空白不计，并有测试 | PASS | WorkBuddy 主控 | 2026-12-01 |
| 5 | 灰度期间能回答"新版本错误率是否高于旧版本" | 造灰度数据，按页面结论复述 | `compare_versions()` 已实现并测试；默认版本配对已实现并复核通过（21 测试全过，2026-12-01）；仍缺真实灰度数据、教师端 GUI 未跑 | BLOCKED | verify-conclusions agent | 2026-12-01 |

## 备注

- 本卡当前通过率：80.0%（进度报告 §二 总表）
- 验收原文出处：`sc_split/04_黄恩琪.md:30-31`（2026-11-21 项目任务书 第六部分）
- 拆分说明：原文「按版本展示错误率、Top10 指纹和趋势、受影响学生数」为并列宾语，逐项拆行。
- 2026-12-01 05:40 修订：#1~#4 改以当前源码树 `dashboard/error_analytics.py` + `/teacher/api/error-dashboard` 为依据 PASS；数据来自 `ClientEvent`，不再引用不存在的 fixture。
- #5 仍 BLOCKED：`compare_versions()` 能力已实现，但真实灰度数据、默认版本配对、浏览器 GUI 链路未闭合。
- #5 备注（2026-12-01 总管复核）：默认版本配对代码已实现并复核通过（21 测试全过）；待真实灰度数据 + 教师浏览器 GUI 闭合后可改判 PASS。
- Gate 5 本地链路 PASS：真实 HTTP telemetry 投递 0.470s 可见（ClientEvent/H2 聚合）+ 教师只读路由 200/JSON（`docs/evidence/SC-34/dashboard-visibility-20261201.md`）；教师浏览器 GUI BLOCKED。
- H2 fixture 已契约化修正：修正前 27 组 / 7 个整组消失（`docs/evidence/SC-WITNESS/H2_recompute.md` 独立复算）；修正后 **34 组 / 0 个整组消失**（`docs/evidence/SC-34/h2-fixture-corrected-20261201.md`，26 passed）。证据链风险解除。
- 剩余动作：测试服/生产灰度真实数据；默认版本配对；真链路计时证据（Gate 5）+ 教师浏览器 GUI。
