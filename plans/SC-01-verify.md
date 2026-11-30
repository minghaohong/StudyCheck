# SC-01 泄露令牌轮换与交付包清理 · 核查表

> 负责人：洪铭浩｜优先级：P0｜复核人：verify-conclusions agent｜创建：2026-12-01｜结论核定：2026-12-01

| # | 验收标准（任务书原文） | 操作 | 证据 | 结论 | 复核人 | 日期 |
|---|---|---|---|---|---|---|
| 1 | 使用旧的三个令牌调用接口，全部返回 401（附 curl 输出）。 | `curl -s -o /dev/null -w '%{http_code}' -H "Authorization: Bearer <旧令牌>" <接口>`，三令牌各一次，贴原始输出 | OVERRIDE 决策卡 `知识卡片/决策/20261126-183039`（旧令牌不轮换、不停用，轮换永久冻结，被正式决策取消）；无 curl 输出可采 | N/A | verify-conclusions agent | 2026-12-01 |
| 2 | 对仓库全历史运行 gitleaks，结果为 0 条泄露（附报告）；如历史中有，记录处理方式。 | `gitleaks detect --source . --log-opts=--all --report-format json -r /tmp/g.json` | `docs/evidence/SC-01/gitleaks-after.txt`（EXIT=0 / 0 leaks）；基线 217 行 `docs/evidence/SC-01/gitleaks-baseline-215-20261201.md`；`R1_R2_verify_matrix.md` R1-F1；Gate 6 PASS | PASS | verify-conclusions agent | 2026-12-01 |
| 3 | 仓库中不存在 *.db、logs、*.bak、build_log 文件；示例 CSV 不含真实姓名。 | `git ls-files \| grep -Ei "(^|/)([^/]*\.bak\|[^/]*\.db\|[^/]*\.sqlite3?\|[^/]*\.log\|build_log[^/]*)$"` | 2026-12-01 05:20：8 个 `.bak-*` / `.038` 备份变体先 `git mv` 到忽略归档目录，再 `git rm --cached` 移出索引；磁盘原件保留，`git ls-files` 复查命中 0。证据：`docs/evidence/SC-01/bak-variants-moved-20261201.md` | PASS | WorkBuddy 主控 | 2026-12-01 |
| 4 | 新令牌没有出现在任何 Git 跟踪文件中。 | `git grep -n -I -E "api_token\|admin_token\|legacy_api_token"` | 未生成新令牌（`hmh_1130/04.md:5`、`05.md:5`）；9 个历史 zip 现行 api_token 属门禁外暴露面（KI-10），验收动作未发生 | FAIL | verify-conclusions agent | 2026-12-01 |
| 5 | 写好一页《交付包生成规范》，放在 docs/。 | `ls docs/ \| grep -i 交付包` | `docs/交付包生成规范.md` 47 行（提交 `851176d`） | PASS | verify-conclusions agent | 2026-12-01 |

## 备注

- 本卡当前通过率：50.0%（进度报告 §二 总表）
- 验收原文出处：`sc_split/01_洪铭浩.md:13-17`（2026-11-21 项目任务书 第六部分）
- 口径提示：进度报告 §10.2 将 #1 判 N/A（OVERRIDE 永久冻结轮换）、#2 判 PARTIAL（缺 `.gitleaksignore` 基线）。
- 2026-12-01 核定小结：PASS 3（#2、#3、#5）/ FAIL 1（#4）/ N/A 1（#1）。#4 缺口为 zip 包单列处置意见（KI-10）。
- 2026-12-01 05:20 修订：主控采纳 verify agent 的提醒，已对 8 个备份变体执行 `git rm --cached`；原件仍在 `文件库/归档备份/`，但不再被 Git 跟踪，#3 可 PASS。
