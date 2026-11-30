# SC-23 三处完成率口径统一（金标准数据） · 核查表

> 负责人：黄恩琪｜优先级：P0｜复核人：verify-conclusions agent｜创建：2026-12-01｜结论核定：2026-12-01

| # | 验收标准（任务书原文） | 操作 | 证据 | 结论 | 复核人 | 日期 |
|---|---|---|---|---|---|---|
| 1 | 三处数值一致 | 金标准数据跑 progress.py / roster_progress.py / reports.py | 32 项金标准实跑 OK、同值断言在（看板=报表=导出），但 `progress.py`/`roster_progress.py` 无 completion_rate，字面"三处"不成立（基线 PARTIAL→FAIL） | FAIL | verify-conclusions agent | 2026-12-01 |
| 2 | 测试进入 CI | `grep -n "golden\\|金标准" .github/workflows/ci.yml` | `ci.yml:59` 会收集 dashboard 测试；测试文件已随分支合入、本地 CI 全绿（518 passed，`docs/evidence/SC-03/local-ci-rerun-20261201.md`）；remote Actions 未跑 | BLOCKED | verify-conclusions agent | 2026-12-01 |
| 3 | 名单查询统一使用 selectors 里的函数 | `grep -rn "roster\\|Student.objects" --include=*.py` | `R1_R2_verify_matrix.md` R2-B2：两处私有过滤清零（`analytics.py:95` / `reports.py:152-157`） | PASS | verify-conclusions agent | 2026-12-01 |
| 4 | 审计人核对 16 处调用点 | 逐处列出 16 个调用点及行号 | 实测外部调用 7 处（凑不到 16），无审计记录无签字 | FAIL | verify-conclusions agent | 2026-12-01 |

## 备注

- 本卡当前通过率：25.0%（进度报告 §二 总表）
- 验收原文出处：`sc_split/03_冯思语.md:22`（2026-11-21 项目任务书 第六部分）
- 拆分说明：原文验收为一句四段。口径提示：分母归实施方黄恩琪，只计一次；冯思语复核结果见 `03_冯思语.md`。
- 2026-12-01 核定小结：PASS 1（#3 名单统一，R2-B2）/ FAIL 2（#1、#4）/ BLOCKED 1（#2，remote Actions 未跑）。缺口：拍板"三处"口径或补齐第三处；出审计清单（按实际 7 处调用点修正验收目标，待主控裁定）。
