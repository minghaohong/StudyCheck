# SC-22 干净机矩阵测试 · 核查表

> 负责人：冯思语｜优先级：P1｜复核人：verify-conclusions agent｜创建：2026-12-01｜结论核定：2026-12-01

| # | 验收标准（任务书原文） | 操作 | 证据 | 结论 | 复核人 | 日期 |
|---|---|---|---|---|---|---|
| 1 | 每个候选版本出一份《矩阵报告》：6 行 × 冒烟 11 步 | 按 M1–M6 六快照 × 11 步填表 | 0.13.0 候选包不存在（安装包/便携包均无，`docs/evidence/SC-22/clean-machine-matrix-plan-20261201.md` §1）；矩阵状态文件 `docs/evidence/SC-22/clean-machine-matrix-20261201.json` 66 格全部 NOT RUN；`quality_gate.py` 双向实测可拦可放行 | BLOCKED | verify-conclusions agent | 2026-12-01 |
| 2 | 结果为通过、不通过或阻塞 | 每格三态判定，不许留空 | 同上——66 格无一格可填（无候选包、无六快照，§6 阻塞清单 1/6 项未解）；工具 `clean_machine_matrix.py --record` 已备 | BLOCKED | verify-conclusions agent | 2026-12-01 |
| 3 | 附反馈编号 | 每格 `feedback_id` 非空 | 66 格 `feedback_id` 全空；无正式反馈通道（§6 阻塞项 7） | BLOCKED | verify-conclusions agent | 2026-12-01 |
| 4 | 任何 P0 不通过即否决发版 | 汇总 P0 项与发版结论 | `docs/release_gate.md:11/:35` + `quality_gate.py:115-116` 三重落地；执行计划 §3 已固化"P0 未确认前任一 FAIL 均按否决处理" | PASS | verify-conclusions agent | 2026-12-01 |

## 备注

- 本卡当前通过率：50.0%（进度报告 §二 总表）
- 验收原文出处：`sc_split/03_冯思语.md:16-17`（2026-11-21 项目任务书 第六部分）
- 拆分说明：原文验收为一段，按分句拆为 4 行。
- 2026-12-01 核定小结：PASS 1（#4）/ BLOCKED 3（#1~#3）。口径注记：PDF 审计将矩阵报告/反馈编号两行判 FAIL（66 格 NOT RUN、feedback_id 全空）、六快照实跑判 N/A；本表按"外部条件缺失（无候选包/无快照/无反馈通道）"判 BLOCKED，两口径并列。
- 剩余动作：构建 0.13.0 候选包 → 六快照就绪 → 按 `clean-machine-matrix-plan-20261201.md` 跑满 66 格并回填反馈编号。
