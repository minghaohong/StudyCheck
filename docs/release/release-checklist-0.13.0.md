# StudyCheck 0.13.0 发布清单（Release Checklist）

> 版本：0.13.0（未发布）｜分支：`release/0.13.0`｜证据冻结：2026-12-01 约 02:00，HEAD `299f67b`（任务简报写的是 `2b4cf7f`，写本文时分支已前进到 `299f67b`）
> 门禁口径：《项目说明与改进任务书》§7.3（8 条），逐条核对见 `文件库/板块交付/20261130_汇总/20261130_按项目任务书_整体完成进度.md` §五（2026-11-30，2026-12-01 复核更新）
> 状态只用 PASS / FAIL / BLOCKED / NOT RUN。**发版结论：NOT READY——8 条门禁通过 2 条（第 6、7 条），其余 6 条未通过，0.13.0 不可发版。**

## 8 条门禁逐条核

| # | 门禁原文 | 状态 | 当前证据位置 | 下一步动作 |
|---|---|---|---|---|
| 1 | CI 全绿；两端测试通过数 ≥ 上版 | **本地 1 项 FAIL / remote BLOCKED** | 最新证据 `docs/evidence/SC-03/local-ci-closeout-20261201.md`（2026-12-01 06:02–06:10，HEAD `4f3417a`）：后端 556 passed、学生端 355 passed、联调 **1 failed / 998 passed / 11 skipped**、版本一致 0.12.1、MD 正向 0 ERROR / 负向预期报红、gitleaks 142 commits 0 泄露。唯一失败为 `04_测试与联调/tests/test_v060_student_flow.py::test_timer_session_reuse_keeps_effective_seconds`（期望 5，实际 0.0），主控 08:10 在 `4f3417a` 上单用例复现确认。上一轮 5 个失败已修掉 4 个，此 1 项为既有问题。且 `git remote -v` 为空，Actions 零运行 | **先修计时会话复用累计缺陷**（见 `AI_TAKEOVER_HANDOVER.md` §7），再配 remote 跑首轮 Actions；两项都过才判 PASS |
| 2 | 清单三处版本＋包内标记＋sha256 一致 | FAIL（0.13.0 口径） | 0.12.1 口径 PASS 的证据：`docs/evidence/SC-02/version-consistency.txt`（2026-12-01：`APP_VERSION`/`VERSION`/`manifest.version` 均 0.12.1，包内 `system/version.json` 0.12.1，两产物 sha256 实测一致）。0.13.0 口径：`03_前端/VERSION` 与 `APP_VERSION` 仍为 0.12.1，仓库内 `update_manifest.json` 仍为 0.12.1，无 0.13.0 产物与清单 | 抬版到 0.13.0 后，用 `tools/release/make_manifest.py` 生成清单并重跑 version-consistency 口径核实，证据落盘 |
| 3 | 冒烟 11 步在 M1/M2 通过；矩阵 M3–M6 无 P0 | FAIL | `docs/evidence/SC-WITNESS/H1_smoke.md`（2026-12-01）：11 步全部 BLOCKED，0 个 PASS；`docs/smoke_checklist.md` 已于 2026-12-01 03:15 入库（`23ddfdd`）；`docs/release_gate.md` P0 清单已入库；无 GUI 前置预检 PASS 见 `docs/evidence/SC-21/smoke-precheck-20261201.md`（6022431）；矩阵 66 格全 NOT RUN、`feedback_id` 全空 | 由另一名成员按当前 `docs/smoke_checklist.md` 独立执行 M1/M2 并签字；构建 0.13.0 候选包后跑 M3–M6 矩阵 |
| 4 | 上两版升级数据完整＋快照＋回滚演练 | BLOCKED | 回滚纸面方法见 `docs/release/rollback-0.13.0.md`；Muse/agent 已生成 `tools/release/upgrade_rollback_drill.py` 并用 0.12.1 包完成工具自测 E1–E7 PASS，见 `docs/evidence/SC-08/upgrade-rollback-drill-20261201.md`；0.13.0 候选包缺失，真实升级/回滚未跑 | 构建 0.13.0 候选包；按 M6/SC-22 真机跑 0.12.1→0.13.0→回滚并留证据 |
| 5 | 故意触发异常，看板 5 分钟内可见 | **本地链路 PASS / GUI BLOCKED** | `docs/evidence/SC-34/dashboard-visibility-20261201.md`：真实 HTTP telemetry 投递 200、0.470s 内 ClientEvent/H2 聚合可见；教师只读路由 `/teacher/api/telemetry-visibility` 用 test client force_login 验证 200/JSON；但非真实浏览器 GUI | 教师浏览器真实登录/页面渲染链路计时；纳入 SC-22 矩阵 |
| 6 | gitleaks 0 泄露 | PASS | `docs/evidence/SC-01/gitleaks-after.txt`（2026-12-01 00:24，gitleaks 8.30.1，71 commits，0 leaks，EXIT=0，基线 58 行）；`docs/evidence/SC-01/gitleaks-baseline-215-20261201.md`（2026-12-01 05:35 更新，基线 **222 行**；最新 06:10 复扫 142 commits / 0 leaks / EXIT=0）；`docs/evidence/R1_R2_verify_matrix.md` R1-F1 行。基线扩容与「旧令牌不轮换、不停用」OVERRIDE 零冲突 | 无。注意：9 个历史 zip 包里的现行 api_token 不在扫描范围内，单列处置，见 `known-issues-0.13.0.md` KI-10 |
| 7 | CHANGELOG／已知问题／回滚方法已写 | PASS | `CHANGELOG.md` 已有 0.12.1 条目（2026-11-21 17:55）、`0.13.0（进行中）` 节和 2026-12-01 R1–R3 推进条目；`docs/release/known-issues-0.13.0.md`（本轮新建）；`docs/release/rollback-0.13.0.md`（本轮新建）。三件齐全 | 文档内容待第二人复核；复核意见回来后修订 |
| 8 | 本版所有卡有 `verify.md` 且结论通过 | FAIL | 24 张 verify 已全部填结论。**权威口径以 `plans/SC-*-verify.md` 逐行状态为准**，用 `py -3.14 scripts/verify_count.py` 重算（2026-12-01 08:10）：106 条 / 计分 97 / **PASS 59、FAIL 15、BLOCKED 23、N/A 9、NOT RUN 0，60.8%**。`docs/evidence/SC-08-verify-summary-20261201.*` 与 `docs/evidence/PDF_COVERAGE_20261201.*` 的汇总数字为多轮手工改判遗留、彼此不一致，已在各自文首加订正说明，不作为权威数字使用。证据未闭合，不发版 | 以 `scripts/verify_count.py` 输出为基线，按 `PDF_COVERAGE_20261201.md` 表 D 清 FAIL；真机/remote/真人 BLOCKED 需外部条件解锁 |

## 汇总

| 状态 | 条数 | 门禁 |
|---|---|---|
| PASS | 2 | 6、7 |
| FAIL | 3 | 2、3、8 |
| BLOCKED | 3 | 1（本地 PASS / remote 未跑）、4（工具自测 / 无候选包）、5（本地链路 PASS / GUI 未跑） |
| NOT RUN | 0 | — |

**发版结论：NOT READY。** Gate 1 本地仍有 1 项失败且缺 remote；Gate 4 工具自测通过但缺 0.13.0 候选包与真实演练；Gate 5 API/路由层通过但缺浏览器 GUI。第 2、3、8 条仍需抬版/真机/逐卡结论。所有状态已于 2026-12-01 08:10 按 `4f3417a` 实测复核。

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
