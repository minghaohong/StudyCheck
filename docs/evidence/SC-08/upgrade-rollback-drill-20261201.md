# SC-08 / Gate 4 升级·回滚演练记录（0.13.0）

> 开始：2026-12-01T12:33:51+08:00｜结束：2026-12-01T12:33:59+08:00｜模式：execute｜工具：`tools/release/upgrade_rollback_drill.py`
> 命令：`py -3.14 --version 0.13.0 --from-version 0.12.1 --execute --workdir C:\Users\hong2\AppData\Local\Temp\studycheck-drill-0130 --json --report`
> 汇总结论：**PASS**（状态词只用 PASS / FAIL / BLOCKED / NOT RUN）

## 版本与包

- 候选版本：0.13.0｜基线版本：0.12.1｜APP_VERSION：0.13.0
- 候选安装包：D:\Dev\StudyCheck\源码工作区\v0714-independent-20261024\release安装包\StudyCheckSetup-v0.13.0.exe｜状态 PASS｜大小 172895559 字节｜sha256 057022cc919eea9988b4ff8b5f00ab3eaa2d446c15e6a115fec077669e44f419｜包内版本 —
- 候选便携包：D:\Dev\StudyCheck\源码工作区\v0714-independent-20261024\release安装包\StudyCheck-v0.13.0-portable.zip｜状态 PASS｜大小 185324605 字节｜sha256 410a8c00898b12026e1f2dfb88a3b8f57aaa25a5d17ca5011dc0d0368b685efd｜包内版本 0.13.0
- 基线便携包：D:\Dev\StudyCheck\源码工作区\v0714-independent-20261024\release安装包\StudyCheck-v0.12.1-portable.zip｜状态 PASS｜大小 178806232 字节｜sha256 1ff2fe11efa37c18a55be7ea1a38e78559c465bdd564f9a14b5dec069aa25845｜包内版本 0.12.1

## 场景与步骤

### P1 候选包 0.13.0 校验（sha256/大小/包内版本标记） — **PASS**

- 说明：安装包 PASS，便携包 PASS——
- [PASS] P1a 安装包校验：StudyCheckSetup-v0.13.0.exe（172895559 字节，sha256 057022cc919eea99…，包内版本 （exe 无此标记，须真机安装后核对））（证据：D:\Dev\StudyCheck\源码工作区\v0714-independent-20261024\release安装包\StudyCheckSetup-v0.13.0.exe）
- [PASS] P1b 便携包校验：StudyCheck-v0.13.0-portable.zip（185324605 字节，sha256 410a8c00898b1202…，包内版本 0.13.0）（证据：D:\Dev\StudyCheck\源码工作区\v0714-independent-20261024\release安装包\StudyCheck-v0.13.0-portable.zip）

### P2 基线包 0.12.1 校验（sha256/大小/包内版本标记） — **PASS**

- 说明：StudyCheck-v0.12.1-portable.zip（178806232 字节，sha256 1ff2fe11efa37c18…，包内版本 0.12.1）
- [PASS] P2a 基线便携包校验：StudyCheck-v0.12.1-portable.zip（178806232 字节，sha256 1ff2fe11efa37c18…，包内版本 0.12.1）（证据：D:\Dev\StudyCheck\源码工作区\v0714-independent-20261024\release安装包\StudyCheck-v0.12.1-portable.zip）

### D1 升级演练 0.12.1 → 0.13.0（workdir 模拟） — **PASS**（耗时 6.71s）

- 证据：baseline_hashes.json / after_upgrade_hashes.json / after_rollback_hashes.json
- [PASS] E1 解压基线版便携包到演练目录：解压完成，system/version.json version=0.12.1（期望 0.12.1）（证据：system/version.json）
- [PASS] E2 建模拟 user_data 基线并记录哈希（升级前快照）：5 个基线文件，哈希清单落盘 baseline_hashes.json（证据：baseline_hashes.json）
- [PASS] E3 备份 user_data（回退用快照）：快照目录 backup_user_data/（5 个文件）（证据：backup_user_data/）
- [PASS] E4 解压候选包到 staging 并核对包内版本标记：staging system/version.json version=0.13.0（期望 0.13.0）（证据：system/version.json）
- [PASS] E5 覆盖升级（程序文件覆盖，user_data 不动）：覆盖 2108 个程序文件，升级后 system/version.json version=0.13.0（期望 0.13.0）（证据：system/version.json）
- [PASS] E6 升级后 user_data 哈希比对（数据完整性）：升级前后全部一致（证据：after_upgrade_hashes.json vs baseline_hashes.json）

### D2 回滚演练 0.13.0 → 0.12.1（user_data 快照恢复+哈希比对） — **PASS**（耗时 6.71s）

- 说明：演练目录里程序文件保持新版（本工具不模拟程序文件回退）；真实回退须按 rollback-0.13.0.md §2（清单回退+重装旧版/热更新回退）在真机执行，属 NOT RUN
- 证据：baseline_hashes.json / after_upgrade_hashes.json / after_rollback_hashes.json
- [PASS] E7 回退：从快照恢复 user_data 并比对哈希：回退后与升级前基线全部一致（证据：after_rollback_hashes.json vs baseline_hashes.json）

## 必须真机做的步骤（本工具不伪装成功）

- [NOT RUN] R1 安装包 exe 覆盖安装 0.13.0（GUI，管理员）：exe 安装器涉及 GUI 交互与系统目录写入，无法在演练目录安全自动化（出处：SC-22 矩阵 M6 干净虚拟机快照上执行）
- [NOT RUN] R2 热更新到 stage=ready 后的启动验证：热更新状态机由 launcher/客户端驱动，须真实进程参与（出处：rollback-0.13.0.md §5 第 1 条）
- [NOT RUN] R3 升级后启动失败 → 第 2 次启动自动回退旧版 + 上报错误事件：SC-08 验收第 2 条，需构造坏版本连启 2 次，工具无法模拟客户端自愈逻辑（出处：plans/SC-08-verify.md #2）
- [NOT RUN] R4 回退后旧版客户端用真实升级前 user_data 正常启动、进度/作答可用：须真实应用读真实数据，演练目录里的 user_data 是合成基线（出处：SC-22 矩阵 M6 失败回退项）
- [NOT RUN] R5 服务端清单回退（GitHub 主源 + 服务器备用源）与数据库快照：涉及生产端，客户端演练工具不得触碰（出处：rollback-0.13.0.md §2.1、§1 第 8 项（NOT RUN））

## 与 Gate 4 的关系

- 全部场景 PASS（仍需真机步骤闭合后才算 Gate 4 完成）。
- 本文件是演练证据，不是纸面方法；回滚步骤口径见 `docs/release/rollback-0.13.0.md`。
- 所有写入只发生在演练目录（--workdir / 系统临时目录），未触碰真实 user_data、生产清单与 release 包目录。
