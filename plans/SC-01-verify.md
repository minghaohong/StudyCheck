# SC-01 泄露令牌轮换与交付包清理 · 核查表

> 负责人：洪铭浩｜优先级：P0｜复核人：自查｜创建：2026-12-01

| # | 验收标准（任务书原文） | 操作 | 证据 | 结论 | 复核人 | 日期 |
|---|---|---|---|---|---|---|
| 1 | 使用旧的三个令牌调用接口，全部返回 401（附 curl 输出）。 | `curl -s -o /dev/null -w '%{http_code}' -H "Authorization: Bearer <旧令牌>" <接口>`，三令牌各一次，贴原始输出 | | 待核 | 自查 | |
| 2 | 对仓库全历史运行 gitleaks，结果为 0 条泄露（附报告）；如历史中有，记录处理方式。 | `gitleaks detect --source . --log-opts=--all --report-format json -r /tmp/g.json` | | 待核 | 自查 | |
| 3 | 仓库中不存在 *.db、logs、*.bak、build_log 文件；示例 CSV 不含真实姓名。 | `git ls-files \| grep -Ei "\.db$\|logs/\|\.bak\|build_log"` | | 待核 | 自查 | |
| 4 | 新令牌没有出现在任何 Git 跟踪文件中。 | `git grep -n -I -E "api_token\|admin_token\|legacy_api_token"` | | 待核 | 自查 | |
| 5 | 写好一页《交付包生成规范》，放在 docs/。 | `ls docs/ \| grep -i 交付包` | | 待核 | 自查 | |

## 备注

- 本卡当前通过率：50.0%（进度报告 §二 总表）
- 验收原文出处：`sc_split/01_洪铭浩.md:13-17`（2026-11-21 项目任务书 第六部分）
- 口径提示：进度报告 §10.2 将 #1 判 N/A（OVERRIDE 永久冻结轮换）、#2 判 PARTIAL（缺 `.gitleaksignore` 基线）。
