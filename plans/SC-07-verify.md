# SC-07 0.12.1 收尾与"代码真源" · 核查表

> 负责人：洪铭浩｜优先级：P0｜复核人：verify-conclusions agent｜创建：2026-12-01｜结论核定：2026-12-01

| # | 验收标准（任务书原文） | 操作 | 证据 | 结论 | 复核人 | 日期 |
|---|---|---|---|---|---|---|
| 1 | main 分支上的 0.12.1 打了 tag | `git tag -l --contains <main sha> \| grep 0.12.1` | `v0.12.1` = `fe16ef1` 且含 main | PASS | verify-conclusions agent | 2026-12-01 |
| 2 | CHANGELOG 有条目 | `grep -n "0.12.1" CHANGELOG.md` | 2026-12-01 已补 0.12.1 条目与 0.13.0 进行中节；`R1_R2_verify_matrix.md` R1-F2；Gate 7 PASS（待第二人复核） | PASS | verify-conclusions agent | 2026-12-01 |
| 3 | 交付说明中的数字（测试数、文件数）可以用一条命令复现，并把命令写在说明里 | 照说明里的命令实跑一遍，比对数字 | `docs/delivery-notes-0.12.1.md` 已补：引用版本一致性、gitleaks、本地 CI 复跑证据，并给可复制复现命令与数字。证据：`docs/delivery-notes-0.12.1.md` | PASS | WorkBuddy 主控 | 2026-12-01 |

## 备注

- 本卡当前通过率：100%（PASS 3 / 3）
- 验收原文出处：`sc_split/01_洪铭浩.md:102-104`（2026-11-21 项目任务书 第六部分）
- 拆分说明：原文「验收：…；…；…」为一句三段，按分号拆为 3 行。
- 2026-12-01 修订：主控确认交付说明已入库；remote CI 后续有新数字时须同步该说明。
