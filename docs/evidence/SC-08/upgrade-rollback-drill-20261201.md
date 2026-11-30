# SC-08 / Gate 4 升级·回滚演练记录（0.13.0）

> 开始：2026-12-01T04:30:01+08:00｜结束：2026-12-01T04:30:24+08:00｜模式：selftest｜工具：`tools/release/upgrade_rollback_drill.py`
> 命令：`py -3.14 --version 0.13.0 --from-version 0.12.1 --selftest --from-portable release安装包/StudyCheck-v0.12.1-portable.zip --workdir C:\Users\hong2\AppData\Local\Temp/studycheck-drill --json --report`
> 汇总结论：**BLOCKED**（状态词只用 PASS / FAIL / BLOCKED / NOT RUN）

## 版本与包

- 候选版本：0.13.0｜基线版本：0.12.1｜APP_VERSION：0.12.1
- 候选安装包：（不存在）｜状态 BLOCKED｜大小 — 字节｜sha256 —｜包内版本 —
- 候选便携包：（不存在）｜状态 BLOCKED｜大小 — 字节｜sha256 —｜包内版本 —
- 基线便携包：release安装包\StudyCheck-v0.12.1-portable.zip｜状态 PASS｜大小 178806232 字节｜sha256 1ff2fe11efa37c18a55be7ea1a38e78559c465bdd564f9a14b5dec069aa25845｜包内版本 0.12.1

## 场景与步骤

### P1 候选包 0.13.0 校验（sha256/大小/包内版本标记） — **BLOCKED**

- 说明：安装包 BLOCKED，便携包 BLOCKED——0.13.0 候选包不存在，Gate 4 升级演练无法开始
- [BLOCKED] P1a 安装包校验：找不到 候选安装包（期望 StudyCheck*-v0.13.0*，放在 release*/ 下或用参数指定）
- [BLOCKED] P1b 便携包校验：找不到 候选便携包（期望 StudyCheck*-v0.13.0*，放在 release*/ 下或用参数指定）

### P2 基线包 0.12.1 校验（sha256/大小/包内版本标记） — **PASS**

- 说明：StudyCheck-v0.12.1-portable.zip（178806232 字节，sha256 1ff2fe11efa37c18…，包内版本 0.12.1）
- [PASS] P2a 基线便携包校验：StudyCheck-v0.12.1-portable.zip（178806232 字节，sha256 1ff2fe11efa37c18…，包内版本 0.12.1）（证据：release安装包\StudyCheck-v0.12.1-portable.zip）

### T1 工具自测：0.12.1 → 0.12.1 同版本全流程（workdir 模拟） — **PASS**（耗时 22.15s）

- 说明：演练目录里程序文件保持新版（本工具不模拟程序文件回退）；真实回退须按 rollback-0.13.0.md §2（清单回退+重装旧版/热更新回退）在真机执行，属 NOT RUN。同版本覆盖+回退哈希全流程各步骤 PASS，证明工具具备判别能力；这是工具自测，不是 Gate 4 通过，也不是 0.13.0 升级演练
- 证据：baseline_hashes.json / after_upgrade_hashes.json / after_rollback_hashes.json
- [PASS] E1 解压基线版便携包到演练目录：解压完成，system/version.json version=0.12.1（期望 0.12.1）（证据：system/version.json）
- [PASS] E2 建模拟 user_data 基线并记录哈希（升级前快照）：5 个基线文件，哈希清单落盘 baseline_hashes.json（证据：baseline_hashes.json）
- [PASS] E3 备份 user_data（回退用快照）：快照目录 backup_user_data/（5 个文件）（证据：backup_user_data/）
- [PASS] E4 解压候选包到 staging 并核对包内版本标记：staging system/version.json version=0.12.1（期望 0.12.1）（证据：system/version.json）
- [PASS] E5 覆盖升级（程序文件覆盖，user_data 不动）：覆盖 2108 个程序文件，升级后 system/version.json version=0.12.1（期望 0.12.1）（证据：system/version.json）
- [PASS] E6 升级后 user_data 哈希比对（数据完整性）：升级前后全部一致（证据：after_upgrade_hashes.json vs baseline_hashes.json）
- [PASS] E7 回退：从快照恢复 user_data 并比对哈希：回退后与升级前基线全部一致（证据：after_rollback_hashes.json vs baseline_hashes.json）

## 必须真机做的步骤（本工具不伪装成功）

- [NOT RUN] R1 安装包 exe 覆盖安装 0.13.0（GUI，管理员）：exe 安装器涉及 GUI 交互与系统目录写入，无法在演练目录安全自动化（出处：SC-22 矩阵 M6 干净虚拟机快照上执行）
- [NOT RUN] R2 热更新到 stage=ready 后的启动验证：热更新状态机由 launcher/客户端驱动，须真实进程参与（出处：rollback-0.13.0.md §5 第 1 条）
- [NOT RUN] R3 升级后启动失败 → 第 2 次启动自动回退旧版 + 上报错误事件：SC-08 验收第 2 条，需构造坏版本连启 2 次，工具无法模拟客户端自愈逻辑（出处：plans/SC-08-verify.md #2）
- [NOT RUN] R4 回退后旧版客户端用真实升级前 user_data 正常启动、进度/作答可用：须真实应用读真实数据，演练目录里的 user_data 是合成基线（出处：SC-22 矩阵 M6 失败回退项）
- [NOT RUN] R5 服务端清单回退（GitHub 主源 + 服务器备用源）与数据库快照：涉及生产端，客户端演练工具不得触碰（出处：rollback-0.13.0.md §2.1、§1 第 8 项（NOT RUN））

## 与 Gate 4 的关系

- Gate 4 结论：BLOCKED。未闭合场景：候选包 0.13.0 校验（sha256/大小/包内版本标记）。T1 工具自测（0.12.1 同版本）只证明工具判别能力，不构成 Gate 4 通过；Gate 4 需要 0.13.0 候选包 + SC-22 M6 真机演练（rollback-0.13.0.md §5 第 1 条）。
- 本文件是演练证据，不是纸面方法；回滚步骤口径见 `docs/release/rollback-0.13.0.md`。
- 所有写入只发生在演练目录（--workdir / 系统临时目录），未触碰真实 user_data、生产清单与 release 包目录。

## 命令记录（2026-12-01 实测，均在 `源码工作区/v0714-independent-20261024/` 下执行）

| # | 命令 | 退出码 | 耗时 | 结论 |
|---|---|---|---|---|
| 1 | `py -3.14 tools/release/upgrade_rollback_drill.py --help` | 0 | <1s | 帮助可用（完成标准 1） |
| 2 | `py -3.14 tools/release/upgrade_rollback_drill.py --version 0.13.0 --from-version 0.12.1`（默认 dry-run） | 1 | 2s | P1 BLOCKED（0.13.0 包不存在）/ P2 PASS / 总体 BLOCKED（完成标准 2、3） |
| 3 | `py -3.14 tools/release/upgrade_rollback_drill.py --version 0.13.0 --from-version 0.12.1 --selftest --from-portable release安装包/StudyCheck-v0.12.1-portable.zip --workdir %TEMP%/studycheck-drill --json --report` | 1 | 23s | T1 工具自测 PASS（E1–E7 全 PASS，22.15s）；总体仍 BLOCKED |

- 退出码 1 是预期结果：候选包缺失时结论 BLOCKED，不编造成功。
- 本证据由 Gate 4 升级/回滚演练 agent（gate4-upgrade）于 2026-12-01 生成；0.12.1 便携包 sha256 `1ff2fe11…9aa25845` 与 `docs/evidence/SC-02/version-consistency.txt`、SC-22 计划 §1 记录一致。
