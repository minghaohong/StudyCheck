# StudyCheck 0.13.0 发布清单（Release Checklist）

> 版本：0.13.0（未发布）｜分支：`release/0.13.0`｜证据冻结：2026-12-01 约 02:00，HEAD `299f67b`（任务简报写的是 `2b4cf7f`，写本文时分支已前进到 `299f67b`）
> 门禁口径：《项目说明与改进任务书》§7.3（8 条），逐条核对见 `文件库/板块交付/20261130_汇总/20261130_按项目任务书_整体完成进度.md` §五（2026-11-30，2026-12-01 复核更新）
> 状态只用 PASS / FAIL / BLOCKED / NOT RUN。**发版结论：NOT READY——8 条门禁通过 2 条（第 6、7 条），其余 6 条未通过，0.13.0 不可发版。**

## 8 条门禁逐条核

| # | 门禁原文 | 状态 | 当前证据位置 | 下一步动作 |
|---|---|---|---|---|
| 1 | CI 全绿；两端测试通过数 ≥ 上版 | **本地 PASS / remote BLOCKED** | 本地全量复现六类作业全绿：`docs/evidence/SC-03/local-ci-rerun-20261201.md`（2026-12-01 02:32–02:40：后端 518 passed、学生端 328 passed、联调 987 passed/11 skipped、版本一致、MD 正向 0 ERROR/负向预期报红、gitleaks 0 泄露）；原始日志 `tmp/local-ci-rerun-20261201/`。上一轮 5 个失败（版本戳、SC-33 心跳复算、代理回退）已修复并精确复跑 6/6。但 `git remote -v` 为空，Actions 零运行，整门禁仍不能判 PASS | 配置远端并跑首轮 Actions；远端通过后把本行改 PASS |
| 2 | 清单三处版本＋包内标记＋sha256 一致 | FAIL（0.13.0 口径） | 0.12.1 口径 PASS 的证据：`docs/evidence/SC-02/version-consistency.txt`（2026-12-01：`APP_VERSION`/`VERSION`/`manifest.version` 均 0.12.1，包内 `system/version.json` 0.12.1，两产物 sha256 实测一致）。0.13.0 口径：`03_前端/VERSION` 与 `APP_VERSION` 仍为 0.12.1，仓库内 `update_manifest.json` 仍为 0.12.1，无 0.13.0 产物与清单 | 抬版到 0.13.0 后，用 `tools/release/make_manifest.py` 生成清单并重跑 version-consistency 口径核实，证据落盘 |
| 3 | 冒烟 11 步在 M1/M2 通过；矩阵 M3–M6 无 P0 | FAIL | `docs/evidence/SC-WITNESS/H1_smoke.md`（2026-12-01）：11 步全部 BLOCKED，0 个 PASS；`docs/smoke_checklist.md` 已于 2026-12-01 03:15 入库（`23ddfdd`）；`docs/release_gate.md` P0 清单已入库；无 GUI 前置预检 PASS 见 `docs/evidence/SC-21/smoke-precheck-20261201.md`（6022431）；矩阵 66 格全 NOT RUN、`feedback_id` 全空 | 由另一名成员按当前 `docs/smoke_checklist.md` 独立执行 M1/M2 并签字；构建 0.13.0 候选包后跑 M3–M6 矩阵 |
| 4 | 上两版升级数据完整＋快照＋回滚演练 | FAIL | 回滚纸面方法见 `docs/release/rollback-0.13.0.md`；尚无真实演练证据，SC-08 快照生成未验证 | 做一次 0.12.1 → 0.13.0 → 回滚 0.12.1 的干净机演练并留记录；补发版前数据库快照与恢复验证 |
| 5 | 故意触发异常，看板 5 分钟内可见 | FAIL | `20261130_按项目任务书_整体完成进度.md` §五 门禁 5；`CHANGELOG.md`「已知未闭环」第 6 条；`docs/evidence/SC-24/R3主控REQ落地.md` §3（桥接端点「入队即成功」，未做外网真发） | 在测试服走一遍真链路（触发 → 回传 → 聚合 → 看板可见，计时），留时间戳证据 |
| 6 | gitleaks 0 泄露 | PASS | `docs/evidence/SC-01/gitleaks-after.txt`（2026-12-01 00:24，gitleaks 8.30.1，71 commits，0 leaks，EXIT=0，基线 58 行）；`docs/evidence/SC-01/gitleaks-baseline-215-20261201.md`（2026-12-01 03:24 更新，测试样例 / 负例 fixture 假值指纹入库，基线 217 行，108 commits，0 leaks，EXIT=0）；`docs/evidence/R1_R2_verify_matrix.md` R1-F1 行。基线扩容与「旧令牌不轮换、不停用」OVERRIDE 零冲突 | 无。注意：9 个历史 zip 包里的现行 api_token 不在扫描范围内，单列处置，见 `known-issues-0.13.0.md` KI-10 |
| 7 | CHANGELOG／已知问题／回滚方法已写 | PASS | `CHANGELOG.md` 已有 0.12.1 条目（2026-11-21 17:55）、`0.13.0（进行中）` 节和 2026-12-01 R1–R3 推进条目；`docs/release/known-issues-0.13.0.md`（本轮新建）；`docs/release/rollback-0.13.0.md`（本轮新建）。三件齐全 | 文档内容待第二人复核；复核意见回来后修订 |
| 8 | 本版所有卡有 `verify.md` 且结论通过 | FAIL | `plans/SC-*-verify.md` 24 份骨架已存在（2026-12-01 实测）；但结论栏全部待核/空，`git grep -l PASS -- plans/` 0 命中；`docs/evidence/R1_R2_verify_matrix.md` 是机器判据，不能替代各卡结论 | 逐卡填结论（PASS / FAIL / BLOCKED / NOT RUN + 证据命令与原始输出），结论未全绿不发版；SC-33 另需三行对照与幂等测试复核（矩阵 R2-B3 备注） |

## 汇总

| 状态 | 条数 | 门禁 |
|---|---|---|
| PASS | 2 | 6、7 |
| FAIL | 5 | 2、3、4、5、8 |
| BLOCKED | 1 | 1（本地 PASS，remote 未真跑） |
| NOT RUN | 0 | — |

**发版结论：NOT READY。** Gate 1 本地六类作业已全绿，但缺少 remote Actions 真跑；第 2 条需抬版 0.13.0 后重跑；第 3、4、5、8 条需真跑、真演练、真链路与逐卡结论。一条不通就发不了版。

## 本轮新建文档

| 文档 | 路径 | 要点 |
|---|---|---|
| 已知问题 | `docs/release/known-issues-0.13.0.md` | KI-01～KI-10，全部有据可查；另列已闭合项（OI-01、OI-02、门禁 6、H2 三数） |
| 回滚方法 | `docs/release/rollback-0.13.0.md` | 0.12.1→0.13.0 与 0.12.0→0.13.0 两条路径；备份清单、回滚动作、验证点、失败处置；演练未做（NOT RUN 项 6 条） |
| 发布清单 | `docs/release/release-checklist-0.13.0.md` | 本文；8 条门禁逐条证据与状态 |

## 复核说明

- 本清单的每一项状态都可在「当前证据位置」列的文件里复核；没有「应该可以」「大概可以」。
- 门禁 2 的状态说明：11-30 汇总曾记第 2 条「通过（2026-12-01 复核）」，那是对 0.12.1 一致性的复核；本清单是 0.13.0 发布清单，0.13.0 版本尚未抬，判 FAIL。如认为门禁 2 应按上版口径判，请铭浩定夺——本表保留两种口径的证据，不抹掉任何一方。
- 门禁 7 的 PASS 建立在两份新建文档「已写」的基础上；「写了」不等于「复核通过」，复核意见回来后修订。
