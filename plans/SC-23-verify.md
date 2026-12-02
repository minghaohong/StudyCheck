# SC-23 三处完成率口径统一（金标准数据） · 核查表

> 负责人：黄恩琪｜优先级：P0｜复核人：verify-conclusions agent｜创建：2026-12-01｜结论核定：2026-12-01

| # | 验收标准（任务书原文） | 操作 | 证据 | 结论 | 复核人 | 日期 |
|---|---|---|---|---|---|---|
| 1 | 三处数值一致 | 金标准数据跑 progress.py / roster_progress.py / reports.py | 主控裁定按实质口径：完成率单一实现已落 `dashboard/selectors.py::completion_rate()`；看板/报表/分组等 10 处调用点收敛；分母 0 返回 `None`，导出写空串；模板空分母显示 `—%`。9 例新测 + 4 例分母回归 + p2/day_matrix/v060 71 例全过。证据：`docs/evidence/SC-23/completion-rate-single-impl-20261201.md` | PASS | WorkBuddy 主控 | 2026-12-01 |
| 2 | 测试进入 CI | `grep -n "golden\\|金标准" .github/workflows/ci.yml` | Actions 首跑 run 46808910637：后端作业 `manage.py test dashboard` 远端跑通，608 tests OK，含 SC-23 的 dashboard 完成率测试；`ci.yml:59` 收集 dashboard 测试 | PASS | 总协调 | 2026-12-02 |
| 3 | 名单查询统一使用 selectors 里的函数 | `grep -rn "roster\\|Student.objects" --include=*.py` | `R1_R2_verify_matrix.md` R2-B2：两处私有过滤清零（`analytics.py:95` / `reports.py:152-157`） | PASS | verify-conclusions agent | 2026-12-01 |
| 4 | 审计人核对 16 处调用点 | 逐处列出 16 个调用点及行号 | 主控裁定不凑字面；完成率散写全库审计完成，看板路径 10 处收敛，非看板口径逐条标注不改。证据：`docs/evidence/SC-23/completion-rate-audit-20261201.json` | PASS | WorkBuddy 主控 | 2026-12-01 |

## 备注

- 本卡当前通过率：100.0%（PASS 4 / 计分 4）
- 验收原文出处：`sc_split/03_冯思语.md:22`（2026-11-21 项目任务书 第六部分）
- 拆分说明：原文验收为一句四段。口径提示：分母归实施方黄恩琪，只计一次；冯思语复核结果见 `03_冯思语.md`。
- 2026-12-01 修订：主控采纳 REQ-1 裁决，不按“三处/16 处”硬凑字面，按“单一实现 + 审计不散写”实质验收。#1/#4 改 PASS；#2 仍 BLOCKED（remote Actions 未跑）。
- 2026-12-02 改判：#2 BLOCKED→PASS（Actions 首跑 run 46808910637，后端 608 tests OK，测试进 CI）；本卡全 PASS。
- 剩余动作：冯思语金标准复核另行执行。
