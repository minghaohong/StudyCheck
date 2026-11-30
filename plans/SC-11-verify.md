# SC-11 论文板块合入主干 · 核查表

> 负责人：廖一涵｜优先级：P1｜复核人：verify-conclusions agent｜创建：2026-12-01｜结论核定：2026-12-01

| # | 验收标准（任务书原文） | 操作 | 证据 | 结论 | 复核人 | 日期 |
|---|---|---|---|---|---|---|
| 1 | PR diff 中除上述文件和挂载外没有其它改动（审计人核对）。 | `git diff --stat main...feat/SC-11-thesis` | 无 PR（`6718a71` 直接提交）；含清单外文件（CHANGELOG +1、05_文档 +62；基线 PARTIAL→FAIL） | FAIL | verify-conclusions agent | 2026-12-01 |
| 2 | 合入后全量测试通过数 ≥ 合入前通过数 + 新增测试数（附前后两次原始输出）。 | 合入前后两次跑全量，留原始输出 | "合入前"输出不存在；主干回归 10/10 实跑过；本地 CI 全绿（`docs/evidence/SC-03/local-ci-rerun-20261201.md`）可作合入后侧，前后对比不成立（基线 PARTIAL→FAIL） | FAIL | verify-conclusions agent | 2026-12-01 |
| 3 | 真实链路：导入 → 观看 → 作答 → 自查 → 提交 → 回执，跑通一次，并验证论文板块的 13 项功能（逐项截图或日志）。 | 走完整链路 + 13 项功能逐项留证 | 13 项功能文档在；截图 0 张（占位说明.txt）；板块无提交→回执环节；真机链路未发生（Gate 3 联动） | FAIL | verify-conclusions agent | 2026-12-01 |
| 4 | Codex CLI 不可用时，论文板块给出明确提示，其它页面不受影响。 | 改名/卸载 codex 命令后进论文页 | `thesis_service.py:27-78` `_codex_failure_hint` + analyze/explain 状态回传 | PASS | verify-conclusions agent | 2026-12-01 |
| 5 | 界面 ID 检查工具通过；回滚说明写在 PR 描述中。 | 跑 ID 检查工具；读 PR 描述 | `ui_id_check.py --allow-new` PASS（0 问题）但默认模式 82 新增；回滚说明不在 PR 且已过期（基线 PARTIAL→FAIL） | FAIL | verify-conclusions agent | 2026-12-01 |

## 备注

- 本卡当前通过率：60.0%（进度报告 §二 总表）
- 验收原文出处：`sc_split/02_廖一涵.md:9-14`（2026-11-21 项目任务书 第六部分）
- 2026-12-01 核定小结：PASS 1（#4）/ FAIL 4（#1~#3、#5）。功能已在主干且可用，但证据链全空（无 PR/前后输出/截图）——"实现完成"不等于"验收 PASS"。
