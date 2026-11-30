# SC-08 升级前数据快照与失败自动回退 · 核查表

> 负责人：冯思语｜优先级：P1｜复核人：verify-conclusions agent｜创建：2026-12-01｜结论核定：2026-12-01

| # | 验收标准（任务书原文） | 操作 | 证据 | 结论 | 复核人 | 日期 |
|---|---|---|---|---|---|---|
| 1 | 升级后 backups 目录出现快照，大小合理（不含视频）。 | `ls -l $USER_DATA_DIR/backups`，核大小与排除项 | 快照/恢复/排除/保留份数已在 `services/user_data_snapshot.py` 实现，13 例测试全过；2026-12-01 05:20 主控接线到 `web_desktop/actions.py::prepare_hot_update`（下载前调用，结果含 `user_data_snapshot`）。证据：`docs/evidence/SC-08/user-data-snapshot-implementation-20261201.md` | PASS | WorkBuddy 主控 | 2026-12-01 |
| 2 | 构造一个启动即崩溃的测试版本，第 2 次启动后自动回到旧版本，并上报一条错误事件。 | 造坏版本连启 2 次，看 launcher 行为+服务端计数 | 回退机制 + 36 项测试实跑通过；错误上报已接 `telemetry_sink` 且禁用态零请求；但实机崩溃版验证未发生（`docs/evidence/SC-08/upgrade-rollback-drill-20261201.md` R3 NOT RUN；总体 BLOCKED） | BLOCKED | WorkBuddy 主控 | 2026-12-01 |
| 3 | 从快照恢复后，学习进度和作答与升级前一致（对比文件哈希）。 | 恢复前后 `sha256sum` 对比 | `restore_snapshot` 返回升级前后哈希对比，13 例测试含哈希一致/损坏拒写/路径穿越；但真机真实 `user_data` 恢复未发生（`upgrade-rollback-drill-20261201.md` R4 NOT RUN） | BLOCKED | WorkBuddy 主控 | 2026-12-01 |
| 4 | 磁盘空间不足时跳过快照并给出提示，升级流程不被阻塞。 | 造小配额/填盘后跑升级 | `create_snapshot` 空间检查已实现：低磁盘返回 `skipped_low_disk`、记 warning、不阻塞；disk_usage 异常也收敛；测试覆盖 | PASS | WorkBuddy 主控 | 2026-12-01 |

## 备注

- 本卡当前通过率：12.5%（进度报告 §二 总表）
- 验收原文出处：`sc_split/01_洪铭浩.md:110-113`（2026-11-21 项目任务书 第六部分）
- 2026-12-01 核定小结：PASS 2（#1、#4，代码+测试+热更新入口接线）/ BLOCKED 2（#2、#3，实机崩溃回退与真机恢复未跑）。已证部分：回退机制 + 36 项测试真实；演练工具 `upgrade_rollback_drill.py` 自测 E1–E7 PASS（0.12.1 同版本），P1 候选包校验 BLOCKED（0.13.0 包不存在）、R1–R5 真机步骤 NOT RUN——工具自测不构成 Gate 4 通过。
- 剩余动作：0.13.0 候选包出来后真机演练（Gate 4 联动），#2/#3 届时按演练结果重判。
