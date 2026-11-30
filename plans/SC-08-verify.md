# SC-08 升级前数据快照与失败自动回退 · 核查表

> 负责人：冯思语｜优先级：P1｜复核人：verify-conclusions agent｜创建：2026-12-01｜结论核定：2026-12-01

| # | 验收标准（任务书原文） | 操作 | 证据 | 结论 | 复核人 | 日期 |
|---|---|---|---|---|---|---|
| 1 | 升级后 backups 目录出现快照，大小合理（不含视频）。 | `ls -l $USER_DATA_DIR/backups`，核大小与排除项 | `version_manager.py` 704 行无任何 user_data 压缩实现（zip/make_archive/backups 0 命中） | FAIL | verify-conclusions agent | 2026-12-01 |
| 2 | 构造一个启动即崩溃的测试版本，第 2 次启动后自动回到旧版本，并上报一条错误事件。 | 造坏版本连启 2 次，看 launcher 行为+服务端计数 | 回退机制 + 36 项测试实跑通过（`test_two_start_failures_trigger_auto_rollback` 等）；但"上报错误事件"未接，且实机崩溃版验证未发生（`docs/evidence/SC-08/upgrade-rollback-drill-20261201.md` R3 步 NOT RUN；演练总体结论 BLOCKED）——按任务口径，无真实演练前判 BLOCKED | BLOCKED | verify-conclusions agent | 2026-12-01 |
| 3 | 从快照恢复后，学习进度和作答与升级前一致（对比文件哈希）。 | 恢复前后 `sha256sum` 对比 | 无快照即无恢复；设置页无恢复入口。演练工具自测 E7（快照恢复哈希一致）仅证明工具判别能力，基线是演练目录合成 user_data，不是真机恢复证据（`upgrade-rollback-drill-20261201.md` T1；R4 步 NOT RUN）——按任务口径，无真实演练前判 BLOCKED | BLOCKED | verify-conclusions agent | 2026-12-01 |
| 4 | 磁盘空间不足时跳过快照并给出提示，升级流程不被阻塞。 | 造小配额/填盘后跑升级 | 无 disk_usage 检查逻辑 | FAIL | verify-conclusions agent | 2026-12-01 |

## 备注

- 本卡当前通过率：12.5%（进度报告 §二 总表）
- 验收原文出处：`sc_split/01_洪铭浩.md:110-113`（2026-11-21 项目任务书 第六部分）
- 2026-12-01 核定小结：FAIL 2（#1、#4，快照机制与空间检查在代码层即缺失）/ BLOCKED 2（#2、#3，实机崩溃回退 R3 与真机恢复 R4 均 NOT RUN；任务口径：无真实演练前判 BLOCKED）。已证部分：回退机制 + 36 项测试真实；演练工具 `upgrade_rollback_drill.py` 自测 E1–E7 PASS（0.12.1 同版本），P1 候选包校验 BLOCKED（0.13.0 包不存在）、R1–R5 真机步骤 NOT RUN——工具自测不构成 Gate 4 通过。
- 剩余动作：实现 user_data 快照生成/恢复/空间检查；接错误上报；0.13.0 候选包出来后真机演练（Gate 4 联动），#2/#3 届时按演练结果重判。
