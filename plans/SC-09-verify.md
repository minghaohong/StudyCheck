# SC-09 云端环境：测试服、部署、备份、监控 · 核查表

> 负责人：洪铭浩｜优先级：P1｜复核人：verify-conclusions agent｜创建：2026-12-01｜结论核定：2026-12-01

| # | 验收标准（任务书原文） | 操作 | 证据 | 结论 | 复核人 | 日期 |
|---|---|---|---|---|---|---|
| 1 | 从干净服务器按 docs/cloud.md 搭出测试服，用时 ≤ 2 小时（廖一涵实际操作并记录）。 | 廖一涵实操，记开始/结束时间 | 需廖一涵实操 + 真实安装，被上线冻结挡住（`hmh_1130/11.md:77-78`）；PDF 审计口径记 N/A | N/A | verify-conclusions agent | 2026-12-01 |
| 2 | 部署一个故意让 /health/ 失败的版本，脚本自动回滚，服务恢复（附输出）。 | 改坏 /health/ 后跑 `deploy.sh`，贴输出 | `deploy/deploy.sh` 无备份无回滚（grep rollback/回滚/备份 0 命中）；deploy.sh 回滚已实现并复核通过（mock 12/12），待真机部署演练 | BLOCKED | verify-conclusions agent | 2026-12-01 |
| 3 | 从昨天的备份恢复到一台新机器，教师后台数据完整。 | 取昨日备份恢复，登录后台核数据 | 无恢复执行记录（`hmh_1130/10.md:112` 需人工排期）；sc_restore.py 已实现并复核通过（mock 15/15），待真机恢复演练 | BLOCKED | verify-conclusions agent | 2026-12-01 |
| 4 | 停止 receiver 服务，2 分钟内企业微信群收到告警。 | `systemctl stop receiver`，记告警时间 | `wecom_webhook_url` 值为空（`hmh_1130/10.md:96-98`）；告警两缺陷已修并复核通过（mock 5/5），待真实 webhook 地址+上线安装+真机实测 | BLOCKED | verify-conclusions agent | 2026-12-01 |
| 5 | 测试服与正式服的令牌、数据库、域名完全不同（核查人检查配置）。 | 两侧 env/nginx 配置对比，只核变量名与指纹 | 隔离设计在但域名占位、测试服从未安装（基线 PARTIAL→FAIL）；隔离设计已核实到位，待测试服安装+域名定下 | BLOCKED | verify-conclusions agent | 2026-12-01 |

## 备注

- 本卡当前通过率：12.5%（进度报告 §二 总表）
- 验收原文出处：`sc_split/01_洪铭浩.md:122-127`（2026-11-21 项目任务书 第六部分）
- 2026-12-01 核定小结：BLOCKED 4（#2~#5）/ N/A 1（#1）。整卡卡在"测试服未安装"这一外部条件上；改造 deploy.sh（备份→自检→回滚）、接 webhook、排期恢复演练是本卡三个硬缺口。
