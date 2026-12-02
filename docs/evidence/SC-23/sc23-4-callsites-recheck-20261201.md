# SC-23-4 复核证据 · 审计人核对 16 处调用点——全仓重数审计清单（2026-12-01）

- 复核人：SC-23 复核 worker（A2 组，只复核）
- 仓库：`D:\Dev\StudyCheck`，分支 `release/0.13.0`，HEAD `b423ccafbf523364aa011384e00d2d67401a6b77`
- 原结论：FAIL（实测外部调用 7 处凑不到 16、无审计记录）→ **本次复核：PASS（审计完成；“16”仅在字面命中口径下成立，见下）**
- 依据：本次全仓 `git grep` 重数 + `docs/evidence/SC-23/completion-rate-audit-20261201.json`

## 结论先行

- **真实生产调用点：10 处**（外部 9 处 + `selectors.py` 内部 1 处），全部收敛于
  `dashboard/selectors.py:68 completion_rate()`，清单见下。
- **字面命中 `completion_rate(` 的生产代码行：16 行** = 10 处真实调用 + 5 行注释 + 1 行函数定义。
- 旧证据“实测外部调用 7 处”是收敛前的数字，现为外部 9 处；审计记录现已存在
  （`completion-rate-audit-20261201.json`：10 处收敛 + 17 处非看板口径标注 + 5 处测试断言引用）。
- 验收目标“16 处调用点”与真实调用点口径不一致，修正建议见“口径修正建议”节（只建议，不改 PDF 口径）。

## 重数命令（本次独立跑）

```text
命令：git -C D:\Dev\StudyCheck grep -n "completion_rate(" -- "*.py" | findstr /V tests_
退出码：0，耗时约 4s
命令：git -C D:\Dev\StudyCheck grep -c "completion_rate(" -- "*.py"
退出码：0
```

## 全仓重数结果

### A. 生产代码（v0714 后端，`*.py`，不含 tests_）：16 行命中

| 文件 | 行 | 性质 |
|---|---|---|
| dashboard/analytics.py | 206 | 注释：`# SC-23：完成率唯一实现见 selectors.completion_rate()，分母 0 返回 None。` |
| dashboard/analytics.py | 207 | **调用**：`selectors.completion_rate(submitted_count, student_rows)` |
| dashboard/analytics.py | 251 | **调用**：`selectors.completion_rate(len(done & target_set) if target_set else len(done), total)` |
| dashboard/analytics.py | 271 | **调用**：`selectors.completion_rate(len(done), total)` |
| dashboard/analytics.py | 294 | **调用**：`selectors.completion_rate(len(done), eligible_members)` |
| dashboard/group_learning_analytics.py | 60 | 注释：`# SC-23：完成率唯一实现见 selectors.completion_rate()，分母 0 返回 None。` |
| dashboard/group_learning_analytics.py | 61 | **调用**：`completion_rate(done, target)` |
| dashboard/group_learning_analytics.py | 86 | **调用**：`completion_rate(completed, target)` |
| dashboard/reports.py | 305 | 注释：`# SC-23：完成率唯一实现见 selectors.completion_rate()，分母 0 返回 None。` |
| dashboard/reports.py | 306 | **调用**：`selectors.completion_rate(len(submitted), students)` |
| dashboard/reports.py | 450 | 注释：`# SC-23：完成率唯一实现见 selectors.completion_rate()。此处 members …` |
| dashboard/reports.py | 452 | **调用**：`selectors.completion_rate(len(done), members)` |
| dashboard/reports.py | 475 | **调用**：`selectors.completion_rate(len(done & scope) if scope else len(done), total)` |
| dashboard/selectors.py | 68 | **定义**：`def completion_rate(done, total):` |
| dashboard/selectors.py | 301 | 注释：`# SC-23：完成率唯一实现见 selectors.completion_rate()，此处只传 …` |
| dashboard/selectors.py | 303 | **调用**：`completion_rate(matrix_cells_done, matrix_cells_total)` |

小计：真实调用 10 处（analytics 4、reports 3、group_learning 2、selectors 内部 1），
其中 selectors.py 之外的外部调用 9 处；注释 5 行；定义 1 行；合计 16 行。

### B. 测试代码：15 行命中

`dashboard/tests_sc23_completion_rate.py` 命中 15 行（含定义引用与断言调用），
均为测试代码，不计入生产调用点。

### C. 另一后端副本

`homework-progress-live-20261026` 副本中 `completion_rate(` 命中 0 行
（只有 `"completion_rate": round(...)` 内联字典键），不在当前 v0714 树收敛范围内；
审计 JSON 的 scope 亦限定为 v0714 后端 `dashboard/`（递归含 `views/`）。

### D. 非 completion_rate 的百分率写法

审计 JSON 另登记 17 处非看板口径 `100 *` 写法（分数换算/及格率/占比/学生端进度/
通知送达率等）并逐条标注不收敛，本次未逐行复算——其分类与 SC-23-1 的 PASS 结论一致，
即它们不是教师看板完成率。

## 口径修正建议（只建议，不擅自改 PDF 口径）

验收原文“审计人核对 16 处调用点”存在两种读法，实测数字只在其中一种下成立：

1. **按“真实生产调用点”读：实际 10 处**（外部 9 + 内部 1）。建议 PDF 口径修正为
   “10 处生产调用点全部收敛于 `dashboard/selectors.py:68 completion_rate()`”，
   并附本清单逐处行号。
2. **按“字面 grep `completion_rate(` 命中行”读：实际 16 行**，但其中 5 行是注释、1 行是
   函数定义本身——把注释与定义算作“调用点”会误导后人，不建议保留此读法。
3. 旧证据“实测外部调用 7 处”已过期（收敛前数字），现为外部 9 处；若 PDF 沿用旧数，
   需同步更新为 9（外部）/ 10（全部）。

最终采用哪种口径由主控/总管定夺；本复核不改 PDF 口径、不改核查卡。

## 剩余动作

主控定夺上述口径修正建议后，由总管统一改 PDF 审计结论（本 worker 不碰
`PDF_COVERAGE_20261201.json/.md`）。

## 未碰

红级文件、生产服务与数据库、令牌：均未动；未提交 git。
