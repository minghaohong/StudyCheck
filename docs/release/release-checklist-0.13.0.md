# StudyCheck 0.13.0 发布清单（Release Checklist）

> 版本：0.13.0（未发布）｜分支：`release/0.13.0`｜证据冻结：2026-12-02 约 01:51，HEAD `b423cca`（2026-12-02 执行轮 C 组快照同步时更新；此前横幅 2026-12-01 约 02:00 / HEAD 299f67b 已过期）
> 门禁口径：《项目说明与改进任务书》§7.3（8 条），逐条核对见 `文件库/板块交付/20261130_汇总/20261130_按项目任务书_整体完成进度.md` §五（2026-11-30，2026-12-01 复核更新）
> 状态只用 PASS / FAIL / BLOCKED / NOT RUN。**发版结论：NOT READY——8 条门禁通过 3 条（第 2、6、7 条），其余 5 条未通过，0.13.0 不可发版。**

## 8 条门禁逐条核

| # | 门禁原文 | 状态 | 当前证据位置 | 下一步动作 |
|---|---|---|---|---|
| 1 | CI 全绿；两端测试通过数 ≥ 上版 | **PASS（合流后 main 两轮 4 绿）** | 最新证据 `docs/evidence/SC-03/p01-timer-fix-regression-20261201.md`（2026-12-01 08:44，HEAD `b423cca`＋未提交计时补丁）：联调 **999 passed、11 skipped、0 失败**，279.31s，EXIT:0；`test_timer_session_reuse_keeps_effective_seconds` 通过。计时复用缺陷已修好（`receiver/timer_store.py`：SC-33 重算改 lenient，仅对缺字段宽容，显式坏值照样拦）。此前 06:10 全量（HEAD `4f3417a`）：后端 556 passed、学生端 355 passed、联调 1 failed / 998 passed / 11 skipped；唯一失败即该计时用例。且 remote 已于 2026-12-01 09:49 建好（origin https://github.com/minghaohong/StudyCheck.git，release/0.13.0 已 push），Actions 零运行；2026-12-01 12:23 联调全量重跑 1008 passed、11 skipped、0 失败（白名单补 `snapshotRestoreSection` 后），见 `docs/evidence/candidate-package-0.13.0-20261201.md`。2026-12-02 Actions 首跑 run 46808910637（head 890c514，手动 dispatch）：后端 success（608 tests OK，421s）；MD 体检 failure（内容全过，步骤 exit 码逻辑红）；版本一致性 failure（缺 `_build_version.py`）；学生端+联调 failure（pytest 收集闸 RuntimeError，0 执行）；总耗时 8 分 25 秒。三处修复已落盘（ci.yml + 两个 conftest，见 `docs/evidence/SC-03/actions-3red-fix-20261202.md`），待重跑验证。2026-12-03 合流后 main 两轮 4 绿：合流 push run 46927995301（CI 6 分 58 秒，3 作业全 success）+ MD Check run 46927995393（19 秒，success）；稳定性重跑 run 46934193624（CI 3 作业全 success；后端 Ran 608 tests、学生端 413 passed、联调 972 passed / 54 skipped / 0 failed，C3 通过）+ MD Check run 46934195640（success）。详见 `docs/evidence/SC-03/merge-verify-20261203.md` | 无（SC-03-1 已按 E1–E3、SC-41-4 已按 V1/V2/V3 改判 PASS；PR 重新验证证据原件见 docs/evidence/SC-03/） |
| 2 | 清单三处版本＋包内标记＋sha256 一致 | PASS | 0.12.1 口径 PASS 的证据：`docs/evidence/SC-02/version-consistency.txt`（2026-12-01：`APP_VERSION`/`VERSION`/`manifest.version` 均 0.12.1，包内 `system/version.json` 0.12.1，两产物 sha256 实测一致）。0.13.0 口径：`03_前端/VERSION` 与 `APP_VERSION` 均为 0.13.0；`update_manifest.json` version 0.13.0，sha256/大小已重生成与产物一致（安装包 172,895,559 B，sha256 `057022cc…e44f419`；便携包 185,324,605 B，sha256 `410a8c00…85efd`）；包内 `system/version.json` 0.13.0；`tools/verify/verify_version.py --installer... --channel stable` 版本一致性通过（2026-12-01 12:33）。证据：`docs/evidence/candidate-package-0.13.0-20261201.md` | 无（清单与版本一致性已核实） |
| 3 | 冒烟 11 步在 M1/M2 通过；矩阵 M3–M6 无 P0 | FAIL | `docs/evidence/SC-WITNESS/H1_smoke.md`（2026-12-01）：11 步全部 BLOCKED，0 个 PASS（清单入库前见证）；2026-12-01 真机 M1（MING）：8 PASS、1 FAIL（S07 自查 incomplete_input_index，提交 MD 无可识别题号，0.13.0 确定性缺陷）、2 BLOCKED（S08/S09 未获授权向生产提交），实测约 57 分钟；M2 未做（需第二台机器）；`docs/smoke_checklist.md` 已于 2026-12-01 03:15 入库（`23ddfdd`）；`docs/release_gate.md` P0 清单已入库；无 GUI 前置预检 PASS 见 `docs/evidence/SC-21/smoke-precheck-20261201.md`（6022431）；矩阵 66 格全 NOT RUN、`feedback_id` 全空；证据 `docs/evidence/SC-21/smoke-m1m2-real-machine-20261201.md` | M1 已跑；S07 已修（2026-12-01 19:21 本地重跑通过），重跑 S07→S09 待铭浩定测试账号/环境；M2 另找一台干净机器；跑 M3–M6 矩阵仍缺 6 台干净机快照 |
| 4 | 上两版升级数据完整＋快照＋回滚演练 | BLOCKED | 回滚纸面方法见 `docs/release/rollback-0.13.0.md`；2026-12-01 12:33 演练工具用真实 0.13.0 候选包跑通 D1+D2，E1–E7 全 PASS（P1/P2 均 PASS），见 `docs/evidence/SC-08/upgrade-rollback-drill-20261201.md`；2026-12-01 真机 R1–R5（MING）：R1 覆盖安装 PASS、R2 热更新激活 PASS、R3 回退触发成功、上报缺口已修（2026-12-01 20:14 冻结复现通过，auto_rollback 事件已进队列）、R4 恢复后 0.12.1 正常启动且数据未变 PASS、R5 未跑（需生产授权）；证据 `docs/evidence/SC-08/gate4-real-machine-20261201.md` | R5 需铭浩明确授权 + 操作窗口 |
| 5 | 故意触发异常，看板 5 分钟内可见 | **本地链路 PASS / GUI BLOCKED** | `docs/evidence/SC-34/dashboard-visibility-20261201.md`：真实 HTTP telemetry 投递 200、0.470s 内 ClientEvent/H2 聚合可见；教师只读路由 `/teacher/api/telemetry-visibility` 用 test client force_login 验证 200/JSON；但非真实浏览器 GUI | 教师浏览器真实登录/页面渲染链路计时；纳入 SC-22 矩阵 |
| 6 | gitleaks 0 泄露 | PASS | `docs/evidence/SC-01/gitleaks-after.txt`（2026-12-01 00:24，gitleaks 8.30.1，71 commits，0 leaks，EXIT=0，基线 58 行）；`docs/evidence/SC-01/gitleaks-baseline-215-20261201.md`（2026-12-01 05:35 更新，基线 **224 行**；最新 06:10 复扫 142 commits / 0 leaks / EXIT=0）；`docs/evidence/R1_R2_verify_matrix.md` R1-F1 行。基线扩容与「旧令牌不轮换、不停用」OVERRIDE 零冲突 | 无。注意：92 个历史 zip 包里的现行 api_token 不在扫描范围内，单列处置，见 `known-issues-0.13.0.md` KI-10 |
| 7 | CHANGELOG／已知问题／回滚方法已写 | PASS | `CHANGELOG.md` 已有 0.12.1 条目（2026-11-21 17:55）、`0.13.0（进行中）` 节和 2026-12-01 R1–R3 推进条目；`docs/release/known-issues-0.13.0.md`（本轮新建）；`docs/release/rollback-0.13.0.md`（本轮新建）。三件齐全 | 无（第二人复核缺口已于 2026-12-01 09:14 销掉） |
| 8 | 本版所有卡有 `verify.md` 且结论通过 | FAIL | 28 张 verify 已全部填结论。**权威口径以 `plans/SC-*-verify.md` 逐行状态为准**，用 `py -3.14 scripts/verify_count.py` 重算（2026-12-04）：124 条 / 计分 114 / **PASS 90、FAIL 2、BLOCKED 22、N/A 10、NOT RUN 0，78.9%**。`docs/evidence/SC-08-verify-summary-20261201.*` 与 `docs/evidence/PDF_COVERAGE_20261201.*` 的汇总数字为多轮手工改判遗留、彼此不一致，已在各自文首加订正说明，不作为权威数字使用。证据未闭合，不发版 | 清 FAIL 2 项（SC-04-2、SC-21-3）与 BLOCKED 23 项，verify 全绿后改 PASS |

## 汇总

| 状态 | 条数 | 门禁 |
|---|---|---|
| PASS | 4 | 1、2、6、7 |
| FAIL | 2 | 3、8 |
| BLOCKED | 2 | 4（R1–R4 通过，R5 未跑）、5（本地链路 PASS / GUI 未跑） |
| NOT RUN | 0 | — |

**发版结论：NOT READY。** Gate 1 已于 2026-12-03 按合流后 main 两轮 4 绿改 PASS（run 46927995301/46927995393、46934193624/46934195640）；Gate 4 真机 R1/R2/R3/R4 已通过（2026-12-01 20:14 冻结复现通过），仅 R5 未跑；Gate 5 API/路由层通过但缺浏览器 GUI。第 2 条已于 2026-12-01 12:33 按 0.13.0 候选包重跑清单核实通过；第 3、8 条仍需真机/逐卡结论。Gate 3/4/8 状态已于 2026-12-01 20:23 按修后改判与 verify 重算更新；Gate 8 数字于 2026-12-01 20:50 按三路由落盘改判与 verify 重算更新（PASS 83 / FAIL 2 / BLOCKED 29，72.8%）；Gate 8 数字于 2026-12-02 02:06 按 A 组执行轮改判（SC-05-2、SC-11-5 改判 PASS）与 verify 重算更新（PASS 85 / FAIL 2 / BLOCKED 27，74.6%）；Gate 8 数字于 2026-12-02 02:25 按 SC-13-1 改判 PASS（B1 落盘+真机重跑）与 verify 重算更新（PASS 86 / FAIL 2 / BLOCKED 26，75.4%）；Gate 1 于 2026-12-02 按 Actions 首跑（run 46808910637，3 红 1 绿）改 FAIL，三处修复已落盘待重跑；Gate 8 数字于 2026-12-02 按 SC-03 裁决改判与 verify 重算更新（PASS 88 / FAIL 3 / BLOCKED 23，77.2%）；Gate 1 于 2026-12-03 按合流后 main 两轮 4 绿改 PASS；Gate 8 数字于 2026-12-03 按 SC-03-2 改判 PASS 与 verify 重算更新（PASS 89 / FAIL 2 / BLOCKED 23，78.1%）；Gate 8 数字于 2026-12-04 按 SC-03-1 与 SC-41-4 改判 PASS 与 verify 重算更新（PASS 90 / FAIL 2 / BLOCKED 22，78.9%）。

## 本轮新建文档

| 文档 | 路径 | 要点 |
|---|---|---|
| 已知问题 | `docs/release/known-issues-0.13.0.md` | KI-01～KI-10，全部有据可查；另列已闭合项（OI-01、OI-02、门禁 6、H2 三数） |
| 回滚方法 | `docs/release/rollback-0.13.0.md` | 0.12.1→0.13.0 与 0.12.0→0.13.0 两条路径；备份清单、回滚动作、验证点、失败处置；演练未做（NOT RUN 项 6 条） |
| 发布清单 | `docs/release/release-checklist-0.13.0.md` | 本文；8 条门禁逐条证据与状态 |

## 复核说明

- 本清单的每一项状态都可在「当前证据位置」列的文件里复核；没有「应该可以」「大概可以」。
- 门禁 2 的状态说明：11-30 汇总曾记第 2 条「通过（2026-12-01 复核）」，那是对 0.12.1 一致性的复核；本清单是 0.13.0 发布清单，2026-12-01 12:29 候选包构建完成、12:33 清单重生成并通过 version-consistency 核实，0.13.0 口径判 PASS。0.12.1 口径的证据保留在上文，不抹掉任何一方。
- 门禁 7 的 PASS 建立在两份新建文档「已写」的基础上；第二人复核缺口已于 2026-12-01 09:14 销掉。
