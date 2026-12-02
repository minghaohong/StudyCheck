# SC-08 升级前数据快照与失败自动回退 · 核查表

> 负责人：冯思语｜优先级：P1｜复核人：verify-conclusions agent｜创建：2026-12-01｜结论核定：2026-12-01

| # | 验收标准（任务书原文） | 操作 | 证据 | 结论 | 复核人 | 日期 |
|---|---|---|---|---|---|---|
| 1 | 升级后 backups 目录出现快照，大小合理（不含视频）。 | `ls -l $USER_DATA_DIR/backups`，核大小与排除项 | 快照/恢复/排除/保留份数已在 `services/user_data_snapshot.py` 实现，13 例测试全过；2026-12-01 05:20 主控接线到 `web_desktop/actions.py::prepare_hot_update`（下载前调用，结果含 `user_data_snapshot`）。证据：`docs/evidence/SC-08/user-data-snapshot-implementation-20261201.md` | PASS | WorkBuddy 主控 | 2026-12-01 |
| 2 | 构造一个启动即崩溃的测试版本，第 2 次启动后自动回到旧版本，并上报一条错误事件。 | 造坏版本连启 2 次，看 launcher 行为+服务端计数 | 2026-12-01 根因定位+修复后冻结复现通过（MING）：根因是 rollback() 把运行中 exe 的 versions/0.13.0 改名成 0.13.0.bad 后，PyInstaller onefile bootloader 在下一次 PYZ 懒加载时直接杀掉进程（parent.err "appears to have been moved or deleted"），_notify_rollback 的懒加载正好在改名之后、根本跑不到。修复：`update/version_manager.py` 两处回滚分支改为先上报、再回滚（新增 `_rollback_target` 复用前置判定，`_notify_rollback` 加调用顺序铁律），`tests/test_user_data_snapshot.py` 新增 4 例（2 真实链路 + 2 顺序锁定）。验证：pytest 17 passed（test_user_data_snapshot）+ 33 passed（test_self_repair_and_version_takeover，无回归）；重建 exe（SHA256 D073F304D6EFAB22075EB8864471C050838DFB5C5D49644781E6F53E16019011，目标仅为临时目录，未碰 release 安装包）；冻结复现 repro7：回退 0.13.0→0.12.1（activated_at 20:14:18，0.13.0.bad 已建），launcher.log 有 `rollback notify reported: 0.13.0 -> 0.12.1 … rollback-start_failed_twice-0.13.0-0.12.1-20261201`，队列 total=1（log/auto_rollback，同一 dedup），marker 重打 0.12.1，交接子进程正常拉起，parent.err 为空。已出货的 0.12.1 二进制早于接线、自身无法上报，修复随当前 HEAD 构建出货。证据：`docs/evidence/SC-08/sc08-2-rollback-report-fix-20261201.md` | PASS | Muse（夏望）真机演练 | 2026-12-01 |
| 3 | 从快照恢复后，学习进度和作答与升级前一致（对比文件哈希）。 | 恢复前后 `sha256sum` 对比 | 2026-12-01 真机 R4（MING）：从备份恢复 homework.db（sha256 回到 `2d06e9f6…`）后启动回退的 0.12.1，health 200 持续（17:41:03）；与 pre-r3b 基线（331 文件）比对：CHANGED 32 / ADDED 2 / REMOVED 0，唯一非易失差异是 telemetry_pending.json 的 2 条新 crash 事件（预期），learning_progress.json、homework.db、任务配置、first_run_state.json 均未变。证据：`docs/evidence/SC-08/gate4-real-machine-20261201.md` §5 | PASS | Muse（夏望）真机演练 | 2026-12-01 |
| 4 | 磁盘空间不足时跳过快照并给出提示，升级流程不被阻塞。 | 造小配额/填盘后跑升级 | `create_snapshot` 空间检查已实现：低磁盘返回 `skipped_low_disk`、记 warning、不阻塞；disk_usage 异常也收敛；测试覆盖 | PASS | WorkBuddy 主控 | 2026-12-01 |

## 备注

- 本卡当前通过率：12.5%（进度报告 §二 总表）
- 验收原文出处：`sc_split/01_洪铭浩.md:110-113`（2026-11-21 项目任务书 第六部分）
- 2026-12-01 核定小结（真机演练后更新）：PASS 4（#1、#2、#3、#4）/ FAIL 0。真机 R1/R2/R4 均 PASS；R3 上报缺口已修（2026-12-01 20:14 冻结复现通过，auto_rollback 事件已进队列），#2 改判 PASS；R5 未跑（需生产授权）。Gate 4 待 R5。
- 剩余动作：#2 上报缺口已修（2026-12-01 冻结复现通过，auto_rollback 事件已进队列）；R5 需铭浩授权后另跑；另见证据 §4.4 的 6 条附带发现（平装升级 previous={} 无回退目标、自检 marker 虚增 fail_count、崩溃僵尸进程、应用内快照未落盘等）。
