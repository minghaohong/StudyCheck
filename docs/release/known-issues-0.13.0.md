# StudyCheck 0.13.0 已知问题（Known Issues）

> 版本：0.13.0（未发布）｜分支：`release/0.13.0`｜证据冻结：2026-12-01 约 09:10，HEAD `b423cca`
> 纪律：本文件只写当前仓库真实存在的缺口，每条给齐「现象 / 影响 / 规避 / 跟踪来源」；没有凭空编造的条目。状态只用 PASS / FAIL / BLOCKED / NOT RUN。
> 注意：0.13.0 处于「已做好、待上线」冻结期，本文档的写作与发布判断均不改动生产、不发版。

## KI-01 · 无 remote CI 真跑（门禁 1）

- **现象**：仓库无 remote（`git remote -v` 为空，2026-12-01 实测）；GitHub Actions 零运行记录。`.github/workflows/ci.yml` 已不再空转，但尚无 remote 可触发。
- **本地进展（截至 2026-12-01 08:10 最新）**：`docs/evidence/SC-03/local-ci-closeout-20261201.md`（06:02–06:10，HEAD `4f3417a`）：后端 556 passed、学生端 355 passed、联调 **1 failed / 998 passed / 11 skipped**、版本一致、MD 正向 0 ERROR / 负向预期报红、gitleaks 142 commits 0 泄露。上一轮 5 个失败已修掉 4 个；剩余 1 项为 `test_timer_session_reuse_keeps_effective_seconds`（期望 `effective_seconds=5`，实际 0.0），主控已单用例复现确认。
- **本地进展（2026-12-01 08:44 修好后重跑）**：主控修好计时复用缺陷（`receiver/timer_store.py`：SC-33 重算改 lenient）后全量重跑：联调 **999 passed、11 skipped、0 失败**，279.31s，EXIT:0；`test_timer_session_reuse_keeps_effective_seconds` 通过。证据见 `docs/evidence/SC-03/p01-timer-fix-regression-20261201.md`。
- **影响**：门禁 1 的本地部分**已全绿**（999 passed、0 失败，2026-12-01 08:44 重跑），且“CI 全绿”在任务书口径下仍需远端 CI 真跑；不能把本地证据当成 remote Actions 记录。
- **规避**：给仓库配 remote、推送 `release/0.13.0`、跑通首轮 Actions；远端绿后才能把门禁 1 判 PASS。
- **跟踪来源**：`docs/evidence/SC-03/local-ci-closeout-20261201.md`（最新）；`docs/evidence/SC-03/local-ci-rerun-20261201.md`；`docs/release/release-checklist-0.13.0.md` Gate 1；`AI_TAKEOVER_HANDOVER.md` §7（缺陷定位）；`docs/evidence/SC-03/p01-timer-fix-regression-20261201.md`（2026-12-01 全量重跑 999/11/0，计时已修好）。

## KI-02 · GUI 冒烟 11 步未真跑（门禁 3）

- **现象**：隔离见证 `docs/evidence/SC-WITNESS/H1_smoke.md`（2026-12-01，`22a0191`）11 步全部 BLOCKED，0 个 PASS。2026-12-01 03:15 主控已补入 `docs/smoke_checklist.md` 与 `docs/release_gate.md`，但尚无独立执行人按当前清单完成 11 步；矩阵 66 格全 NOT RUN，`feedback_id` 全空。
- **影响**：安装、首启引导、导入 MD、在线播放、下载播放、作答、自查、提交、回执、检查更新、一键反馈——没有任何一步在真机 GUI 上完成并签字；静态探针不构成冒烟。
- **规避**：由另一名成员按当前 `docs/smoke_checklist.md` 独立执行一次，每步留截图/日志/回执/JSON；M1/M2 全 PASS 且矩阵无 P0 后才能判门禁 3。
- **跟踪来源**：`docs/smoke_checklist.md`；`docs/release_gate.md`；`docs/evidence/SC-WITNESS/H1_smoke.md`；`docs/evidence/SC-22/clean-machine-matrix-plan-20261201.md`。

## KI-03 · 升级与回滚演练未做（门禁 4）

- **现象**：无回滚演练记录；SC-08 快照生成未验证；干净机 0.12.0 / 0.12.1 → 0.13.0 热更新到 `stage=ready` 且 `user_data` 完好，未验证。
- **影响**：一旦 0.13.0 发版后出问题，回滚步骤是纸面步骤，没有一次真实演练背书；升级路径本身也没在干净机上跑通过。
- **规避**：发版前至少做一次 0.12.1 → 0.13.0 → 回滚 0.12.1 的干净机演练并留记录；演练前不要发版。回滚纸面步骤见 `docs/release/rollback-0.13.0.md`。
- **跟踪来源**：`CHANGELOG.md`「已知未闭环」第 3、5 条；`20261130_按项目任务书_整体完成进度.md` §五 门禁 4。

## KI-04 · 异常 5 分钟内看板可见的真链路未做（门禁 5）

- **现象**：H2 无生产聚合，需手工带参（`?a=&b=`）；SC-34 看板能显示造数据，但没有一次「故意触发异常 → 5 分钟内在看板看到」的真链路实测。
- **影响**：无法回答「线上出问题后，教师/运维能不能在 5 分钟内看到」；telemetry 回传（SC-04b / M5）只在单测层面通过，未上线、未接生产聚合。
- **规避**：在测试服上走一遍真链路（触发 → 回传 → 聚合 → 看板可见，计时），留时间戳证据；未做之前，门禁 5 判 FAIL。
- **跟踪来源**：`20261130_按项目任务书_整体完成进度.md` §五 门禁 5；`CHANGELOG.md`「已知未闭环」第 6 条。

## KI-05 · verify 结论未全转绿（门禁 8）

- **现象（2026-12-01 约 09:10 订正）**：24 张 `plans/SC-*-verify.md` **已全部填结论**（初版「结论栏全待核」的描述已过时）。按 `py -3.14 scripts/verify_count.py` 重算：106 条 / 计分 97 / PASS 62、FAIL 5、BLOCKED 30、N/A 9，通过率 63.9%，远未全绿。注意 `docs/evidence/SC-08-verify-summary-20261201.*` 与 `PDF_COVERAGE_20261201.*` 的汇总数字彼此不一致，属多轮手工改判遗留，已在文首订正，权威值以 plans 逐行重算为准。
- **影响**：门禁 8「本版所有卡有 `verify.md` 且结论通过」不成立；R1/R2 机器判矩阵（`docs/evidence/R1_R2_verify_matrix.md`，R1-F1～R2-E2E3E4 全 PASS）是机器判据，不能替代各卡 verify 结论。
- **规避**：逐卡填结论（PASS / FAIL / BLOCKED / NOT RUN + 证据命令与原始输出），结论未全绿之前不发版。
- **跟踪来源**：`plans/` 24 份（2026-12-01 实测）；`CHANGELOG.md`「已知未闭环」第 7 条。

## KI-06 · 0.13.0 版本已抬（工作区未提交），无 0.13.0 产物与清单

- **现象**：`03_前端/VERSION`、`storage/_build_version.py` 的 `APP_VERSION` 已抬到 0.13.0（工作区，未提交；2026-12-01 总管验收通过）；`update_manifest.json` 的 version 已是 0.13.0，但 sha256/大小/changelog 仍是 0.12.1 的值；包内 `system/version.json` 由构建时从 VERSION 生成；无 0.13.0 安装包、便携包与清单（待 make_manifest.py 重生成）。
- **影响**：门禁 2 按 0.13.0 口径无法通过（0.12.1 三处一致是 PASS，但那是上版的证据，不是本版的）；`tools/release/make_manifest.py`（SC-02 / M2，9 例单测）尚未对 0.13.0 跑过。
- **规避**：版本已抬到 0.13.0（2026-12-01，工作区未提交）；构建 0.13.0 安装包后重跑 `docs/evidence/SC-02/version-consistency.txt` 的核实口径（`APP_VERSION` / `VERSION` / `manifest.version` 三处 + 包内标记 + 两产物 sha256），并把新版证据落盘。
- **跟踪来源**：`docs/evidence/SC-02/version-consistency.txt`（2026-12-01，只读核实，结论是 0.12.1 一致）；`CHANGELOG.md`「0.13.0（进行中）」节首段；H1 S10。

## KI-07 · H2 fixture 口径偏差（OI-03，已修正）

- **修正前现象**：`fixtures/h2_error_fixture.json`（234 条）与正式投递口径有五处偏差：① `payload` 用 `reason_code` 键，契约规定是 `failure_reason`，64/64 条全命中；② 12 条 `bvid` 为 9 位 `BV1XXXXXXXX` 占位符，被 `invalid_key` 挡掉；③ 1 条 `reason_code = "unexpected_new_code"` 不在三值白名单；④ 234 条里 170 条是 crash 事件（不进视频队列），实际视频事件 64 条、修正前有效 51 条；⑤ `assignment_id` 与 `course` 不是 1:1，同一三元组可落进不同课程文件。
- **修正前影响**：7 个问题组因无其他有效上报而整组消失，下游零痕迹（英语精读 12 条事件里 8 条作废，占 67%）；①被 T-B1 读侧 fallback 掩盖（`KEY_FALLBACK: 64/64`）。
- **2026-12-01 已修正**：主控授权 Muse 修正正式 fixture；64 条视频事件全部改用 `failure_reason`，9 位占位符补足 10 位，非法原因码改合法 `video_unavailable`；非法负例拆到 `fixtures/h2_error_fixture_negative.json`。修正后 64 条视频事件全部契约合法，34 个问题组全部导出，无 `KEY_FALLBACK`、无视频事件跳过、无整组消失；`dashboard/tests_repair_queue.py` 26 passed。
- **残留**：偏差 5（跨课程三元组）属造数据产物，按 OI-03 §3.4 暂不改，未来真实跨课程作业才升 v2；`SKIPPED_EVENTS` 中 `non_video=170` 是 crash 不进视频队列的正常结果，不算风险。
- **跟踪来源**：`docs/contracts/OPEN-ISSUES.md` OI-03 §3.7；`docs/evidence/SC-34/h2-fixture-corrected-20261201.md`；`docs/evidence/SC-WITNESS/H2_recompute.md`（修正前历史复算：15 字段 / 27 组 / 7 个整组消失）。

## KI-08 · SC-33 接线需另行复核（已部分复核）

- **现象**：R1/R2 机器判矩阵中 R2-B3（SC-33 接线）曾备注“需三行对照与幂等测试另行复核”。2026-12-01 已补齐 18 例专项测试、三行对照与幂等断言；后续本地 CI 复跑又暴露 `interaction_ok=None` 被误判为 `False` 的缺陷；**2026-12-01 08:44 主控已修好（`receiver/timer_store.py`：SC-33 重算改 lenient，仅对缺字段宽容，显式坏值照样拦），单用例通过、18 例专项全过、全量联调重跑 999 passed、11 skipped、0 失败（279.31s，EXIT:0）。计时复用缺陷已闭合**，见 KI-01 与 `AI_TAKEOVER_HANDOVER.md` §7。
- **影响**：代码与单测层已闭合；但“真实客户端心跳—服务端落库—教师端展示”的端到端真人链路仍需在 Gate 3 / Gate 5 / SC-22 矩阵中复核。
- **规避**：不把 SC-33 单测全过当成产品端到端 PASS；等真机矩阵与看板可见链路闭合后再给最终结论。
- **跟踪来源**：`docs/evidence/R1_R2_verify_matrix.md` R2-B3 行；`docs/evidence/SC-03/local-ci-rerun-20261201.md`；`02_后端/receiver/test_timer_decision_sc33.py`；`docs/evidence/SC-03/p01-timer-fix-regression-20261201.md`（2026-12-01 全量重跑 999/11/0）。

## KI-09 · 本地遥测桥接「入队即成功」，未做外网真发；注入桥未实现

- **现象**：R3 落地证据（`docs/evidence/SC-24/R3主控REQ落地.md` §3）自述：本地桥接端点 `/api/telemetry/report` 与 `/api/feedback/submit` 是「入队即成功」，真实补传依赖后端 URL/令牌配置，未在本轮做外网真发；`window.__studycheckTelemetry` 注入桥未实现，当前前端走 fallback 本地端点。
- **影响**：反馈与遥测在「用户点了、本地收了」层面通了，但「数据真的到了服务端」这段没验证；与 KI-04 是同一缺口的两面。
- **规避**：配好后端 URL/令牌后做一次外网真发实测并留证据；注入桥可作为后续优化，不阻塞发版本文，但要在清单里留着。
- **跟踪来源**：`docs/evidence/SC-24/R3主控REQ落地.md` §3「未闭合项」。

## KI-10 · 9 个历史 zip 包里的现行 api_token（门禁之外）

- **现象**：9 个历史 zip 包里有现行 `api_token`，不在 gitleaks 门禁扫描范围内，属门禁之外、OVERRIDE 之内的独立暴露面。
- **影响**：门禁 6 转绿也不代表这处已解决；旧令牌按 OVERRIDE 冻结轮换/停用，但暴露面本身仍需单列处置意见（谁持有、何时收回）。
- **规避**：单列处置，不与门禁 6 混为一谈；处置前不要把这些 zip 包再分发。
- **跟踪来源**：`20261130_按项目任务书_整体完成进度.md`（11-30 汇总，门禁 6 讨论段）。

## 已闭合，不再列为已知问题

- **OI-01 `old_url` 逐字节一致**：已裁决（方案 1 + 子规则：规范化后等值，`non_video_direct_link` 允许空串并豁免等值校验），已直接落进契约正文（`docs/h2_repair_queue_contract.md`，2026-12-01）。跟踪来源：`docs/contracts/OPEN-ISSUES.md` §1.5.1。
- **OI-02 `status` 三值装不下 `staged`**：已结案（裁决 1：删 `status`，状态只在服务端表维护）。跟踪来源：`docs/contracts/OPEN-ISSUES.md` §2。
- **门禁 6 gitleaks 0 泄露**：已转绿。证据：`docs/evidence/SC-01/gitleaks-after.txt`（2026-12-01 00:24，gitleaks 8.30.1，71 commits，0 leaks，EXIT=0）、R1/R2 矩阵复跑（2026-12-01 01:52，基线 210 行，EXIT=0）与 `docs/evidence/SC-01/gitleaks-baseline-215-20261201.md`（2026-12-01 03:24 更新，测试样例 / 负例 fixture 假值指纹入库，基线 217 行，108 commits，EXIT=0）。注意基线 58→210→215→217→222→224 行的扩容来自测试固件/验收样例假值，与「旧令牌不轮换、不停用」的 OVERRIDE 零冲突。
- **H2 三个关键数字（修正前历史口径）**：独立复算成立（15 字段 / 27 组 / 7 个整组消失），与系统值 diff 为空。该口径描述的是修正前 fixture 的风险；修正后正式 fixture 为 15 字段 / 34 组 / 0 个整组消失。跟踪来源：`docs/evidence/SC-WITNESS/H2_recompute.md` §5、`docs/evidence/SC-34/h2-fixture-corrected-20261201.md`。

## 状态总览

| 编号 | 缺口 | 状态 | 堵住哪条门禁 |
|---|---|---|---|
| KI-01 | 无 remote CI 真跑（本地已全绿） | FAIL | 门禁 1 |
| KI-02 | GUI 冒烟未真跑 | FAIL | 门禁 3 |
| KI-03 | 升级/回滚演练未做 | FAIL | 门禁 4 |
| KI-04 | 5 分钟看板真链路未做 | FAIL | 门禁 5 |
| KI-05 | verify 结论未全转绿 | FAIL | 门禁 8 |
| KI-06 | 0.13.0 版本已抬、无产物与清单 | FAIL | 门禁 2（0.13.0 口径） |
| KI-07 | H2 fixture 口径偏差 | PASS（已修正） | 原 Gate 3 / 5 证据链风险解除 |
| KI-08 | SC-33 端到端一致性待真机复核（单测层已复核通过：18 专项+全量 999/0；计时复用缺陷已修好） | NOT RUN | 门禁 8 |
| KI-09 | 遥测桥接未做外网真发 | NOT RUN | 门禁 5 |
| KI-10 | 历史 zip 包现行 api_token | FAIL | 门禁之外，单列 |

**结论：0.13.0 已知未闭环 9 项，KI-07 已闭合；全部有据可查；发版判断见 `docs/release/release-checklist-0.13.0.md`。**
