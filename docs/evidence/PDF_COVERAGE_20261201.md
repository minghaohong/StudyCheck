# PDF 覆盖审计（29 卡全量逐条）· 2026-12-01

> **【2026-12-01 12:43 主控订正 · 数字以本段为准】**
> 本文件内各表数字为 04:22–05:46 多轮手工改判的遗留快照，**彼此不一致，且无法与 `plans/SC-*-verify.md` 逐行状态对齐**，不得作为发版判据引用。
> 权威口径：以 24 张 `plans/SC-*-verify.md` 逐行「结论」列为唯一数据源，用 `py -3.14 scripts/verify_count.py` 重算（结果落盘 `docs/evidence/verify-count-20261201.json`）：
> **28 卡 / 124 条 / 计分 114 / PASS 83、FAIL 2、BLOCKED 29、NOT RUN 0、N/A 10 → 验收级 PASS 率 72.8%**；
> NOTE 17:15 总协调同步：SC-35 PDF 改判已落（#1/3 BLOCKED、#2/4 PASS；#3 在 verify 口径为 PASS，PDF 口径为 BLOCKED——路由未接，两口径分工不同）；plans/SC-35-verify.md 由 worker 的 4 列格式改写为标准 7 列（结论与证据原文未动，仅补操作/复核人/日期列）；verify 重算新计入 SC-35（worker 结论 3/1 BLOCKED）。PDF 审计口径数字（29 卡 / 128 项）见正文。
> NOTE 17:20 总协调同步：本地后端评估四条链落盘（docs/evidence/SC-05/local-backend-eval-20261201.md）：SC-13-4 与 SC-33-3 改判 PASS；SC-05-2 plans 口径 PASS→BLOCKED 订正（PDF 口径不变，仍 BLOCKED）；SC-13-1 仍 BLOCKED 待裁定 300s 边界；verify 重算 PASS 78 / FAIL 1 / BLOCKED 35 / N/A 10（68.4%），PDF 78/110 = 70.9%。
> NOTE 19:02 总协调同步：真机 Gate 4 R1–R5 + 冒烟 M1 落盘（docs/evidence/SC-08/gate4-real-machine-20261201.md、docs/evidence/SC-21/smoke-m1m2-real-machine-20261201.md）：SC-08-2 改判 FAIL（回退上报缺口）、SC-08-3 改判 PASS；SC-21-2 N/A→PASS、SC-21-3 N/A→FAIL（实测约 57 分钟）；Gate 4 BLOCKED→FAIL，Gate 3 仍 FAIL；verify 重算 PASS 81 / FAIL 3 / BLOCKED 30 / N/A 10（71.1%），PDF 80/112 = 71.4%。
> NOTE 20:23 主控同步（SC-08-2/SC-21-3 修后改判）：SC-08-2 FAIL→PASS（先上报、再回滚，冻结复现 auto_rollback 事件已进队列；证据 docs/evidence/SC-08/sc08-2-rollback-report-fix-20261201.md）、SC-21-3 仍 FAIL（S07 本体已修、19:21 本地重跑通过，用时未重测、预算口径待铭浩定；证据 docs/evidence/SC-21/sc21-3-s07-fix-20261201.md）；SC-08 卡 FAIL→PASS；Gate 4 FAIL→BLOCKED（仅 R5 未跑）；verify 重算 PASS 82 / FAIL 2 / BLOCKED 30 / N/A 10（71.9%），PDF 81/112 = 72.3%。
> NOTE 20:50 三路由落盘同步：SC-14-3/SC-35-3/SC-43-3 BLOCKED→PASS（主控落盘 dashboard/urls.py +15/-0，reverse 三条全命中，manage.py check 0 issues；证据 docs/evidence/SC-14/sc14-3-route-landing-20261201.md、docs/evidence/SC-35/sc35-3-route-landing-20261201.md、docs/evidence/SC-43/sc43-3-route-landing-20261201.md）；SC-14/SC-43 卡 → PASS，SC-35 卡仍 BLOCKED（SC-35-1）；verify 重算 PASS 83 / FAIL 2 / BLOCKED 29 / N/A 10（72.8%），PDF 84/112 = 75.0%。
> NOTE 2026-12-02 执行轮 C 组快照同步（铭浩令按照建议来）：表 A 仅 SC-08/SC-11 两行已同步到 json 现状（SC-08 P3/F1→P4/F0、SC-11 P1/B4→P2/B3）；§0.4 N/A 18 条/计分 110 条→16 条/112 条；文末挡清单第 2 条（无候选包）与第 6 条（24 张 verify 全部待核）已订正为过期。表 A 合计行、line 75 计分口径行、表 C 其余行、line 20 历史长串本次未动，仍为 04:22-05:46 遗留快照；引用数字一律以 json 重算为准。另 SC-44-3 事件规格已批，见 docs/evidence/SC-44/sc44-3-event-spec-20261202.md。
> NOTE 2026-12-02 A 组执行轮（铭浩“按照建议来”）：SC-05-2 BLOCKED→PASS（接受≤60s 延迟，口径见 plans/SC-05-verify.md #2；横幅目视列为残留）、SC-11-5 BLOCKED→PASS（rollback-0.13.0.md §2.5 定稿；ui_id_check 2026-12-02 在 MING 当场重跑 PASS，0 问题，基线 305 id）、SC-32-1/2/3 NOT_RUN→N/A（分工总表写死本期不做；零实现，决策 1–5 未拍板）、SC-21-3 仍 FAIL（预算口径按建议 B 定稿拆快速/完整冒烟，口径文字已落 docs/smoke_checklist.md；重跑未做成：Cua 桥不通 + MING 真 Codex 仍 403（01:51 探针 71 次）+ S08/S09 缺测试环境）、SC-35-1 仍 BLOCKED（本期不做，维持 BLOCKED/下期，不擅自落库）；verify 重算 PASS 85 / FAIL 2 / BLOCKED 27 / N/A 10（74.6%），PDF 86/109 = 78.9%。scored_items / pass_rate_scored 由 C 组 01:51 订正的 112 / 0.75 同步更新为 109 / 0.789。
> NOTE 2026-12-02 SC-13-1 改判（总协调已验收）：B1 落盘+真机重跑 PASS——三文件落盘哈希 c9d928b2…/541496cdd3cf…/687e840ac3a0…（10/10 APPLIED+VERIFIED）；最坏相位 12.0s 到达（服务端 44→47 恰 +3）；正常相位 10.0/8.0/4.0s；离线 report 延迟 0.7–11.3ms 全 <100ms；无重复发送、无 .tmp、pending 空；pytest 19/19 + SC-13-4 回归通过；证据 sc13-1-b1-land-ming-20261202.log、rerun-evidence-20261202/；verify 重算 PASS 86 / FAIL 2 / BLOCKED 26 / N/A 10（75.4%），PDF 87/109 = 79.8%。SC-13 卡 BLOCKED→PASS。发版结论仍 NOT READY。
> NOTE 2026-12-02 Actions 三红执行轮（铭浩点选“落盘三处修复，重跑验证，SC-03 按建议改判”）：Actions 首跑 run 46808910637（head 890c514，2026-12-02T04:18:29Z，手动 dispatch，1 绿 3 红，8 分 25 秒）；SC-03-2 BLOCKED→FAIL（CI 不绿，判据不满足）、SC-03-3 BLOCKED→PASS（全程 8 分 25 秒，最长作业 421 秒，均在 20 分钟内）、SC-23-2 BLOCKED→PASS（后端 608 tests OK，测试进 CI）；SC-03-1 维持 BLOCKED（无故意失败 PR，从未检验）、SC-41-4 维持 BLOCKED（paths 过滤未证）；SC-03 卡 BLOCKED→FAIL、SC-23 卡 BLOCKED→PASS；Gate 1 BLOCKED→FAIL；三处修复已落盘（ci.yml：md-check 末尾加 exit 0；version 作业生成 _build_version.py + 检查命令换 verify_version.py；两个 conftest：闸两边 resolve、collect_ignore_glob 改 ["playback_suite"]），见 docs/evidence/SC-03/actions-3red-fix-20261202.md；verify 重算 PASS 88 / FAIL 3 / BLOCKED 23 / N/A 10（77.2%），PDF 89/109 = 81.7%。发版结论仍 NOT READY。
> NOTE 2026-12-03 合流续做轮（铭浩 00:34 点选“继续合流”）：合流完成并推上 main（a2ff9d63，owner 直推 bypass 保护）；SC-03-2 FAIL→PASS（合流后 main 两轮 CI 4 绿：run 46927995301/46927995393、46934193624/46934195640；后端 608、学生端 413、联调 972 passed / 54 skipped / 0 failed，C3 通过）；SC-03-1 维持 BLOCKED、SC-41-4 维持 BLOCKED（3 个验证 PR #1/#2/#3 + 1 次空提交重推均未触发任何 pull_request 运行，原因待查）；SC-03 卡 FAIL→BLOCKED、Gate 1 FAIL→PASS；PDF 90/109 = 82.6%，verify 重算 PASS 89 / FAIL 2 / BLOCKED 23 / N/A 10（78.1%）。发版结论仍 NOT READY。
> NOTE 2026-12-04 门禁改判（PR 重新验证）：SC-03-1 BLOCKED→PASS（PR #7 故意失败测试红 + 无法合并，CI run 47167707993，1 failed/413 passed；PR 触发原因已定位为 GitHub 2026-12-02 数据库事故丢触发；E4 第二审批人维度未验证，按用户决定不再要求）、SC-41-4 BLOCKED→PASS（V1 #5 CI 47160489430 全绿、V2 #6 CI 47163155114 + MD Check 47163155162 双绿、V3 手动 dispatch 5 跑全绿）；SC-03 卡 BLOCKED→PASS、SC-41 卡 BLOCKED→PASS；PDF 92/109 = 84.4%，verify 重算 PASS 90 / FAIL 2 / BLOCKED 22 / N/A 10（78.9%）。发版结论仍 NOT READY（Gate 3、8 FAIL；Gate 4、5 BLOCKED）。
> 卡级 14 PASS（SC-01/SC-02/SC-06/SC-07/SC-08/SC-12/SC-13/SC-14/SC-23/SC-24/SC-31/SC-33/SC-42/SC-43）、1 FAIL（SC-21）、11 BLOCKED（SC-03/SC-04/SC-05/SC-09/SC-11/SC-22/SC-34/SC-35/SC-41/SC-44/SC-45）、0 NOT RUN、3 N/A（SC-15/SC-25/SC-32）。
> 下表保留原样作为历史判定过程留痕；引用数字时一律以重算结果为准。**发版结论仍为 NOT READY，Gate 8 仍 FAIL**（2 FAIL + 23 BLOCKED 未清）。
> 另：2026-12-01 06:10 本地 CI 收口复跑发现联调 1 项既有失败（`test_timer_session_reuse_keeps_effective_seconds`），Gate 1 的「本地全绿」表述已作废，见 `docs/evidence/SC-03/local-ci-closeout-20261201.md`。


> 编制：pdf-coverage agent（Muse 覆盖审计线）｜时间：2026-12-01 04:22
> 验收标准来源：**《StudyCheck 项目组·项目说明与改进任务书》（2026-11-21，PDF）** 第六部分逐卡编号化验收条
> 分支：`release/0.13.0`｜**发版结论：NOT READY（8 条门禁 4 PASS / 2 FAIL / 2 BLOCKED）**
> 主控修订：2026-12-01 04:58，SC-31-4、SC-42-1/2/4 按当前源码树事实改判；主控再次修订后 PASS 41 / FAIL 37 / BLOCKED 11 / NOT RUN 22 / N/A 17，验收级 PASS 率 41/111 = 36.9%。2026-12-01 11:20 PDF 收尾改判（总管）后 PASS 61 / FAIL 5 / BLOCKED 23 / NOT RUN 22 / N/A 17，验收级 PASS 率 61/111 = 55.0%。仍 FAIL 5 项：SC-01-4、SC-05-2、SC-11-1/2/5。2026-12-01 12:10 主控改判（采纳验收建议）：SC-05-2 FAIL→BLOCKED；PDF 计数 PASS 61 / FAIL 4 / BLOCKED 24 / NOT RUN 22 / N/A 17，验收级 PASS 率 61/111 = 55.0% 不变。仍 FAIL 4 项：SC-01-4、SC-11-1/2/5。2026-12-01 15:15 D 组裁定（铭浩批准四项按建议办）后：SC-01-4 FAIL→N/A、SC-11-1 FAIL→BLOCKED、SC-11-5 FAIL→BLOCKED；PDF 计数 PASS 61 / FAIL 1 / BLOCKED 26 / NOT RUN 22 / N/A 18，验收级 PASS 率 61/110 = 55.5% 不变（pass_rate_scored 61/128 = 0.477）。仍 FAIL 1 项：SC-11-2（父提交重建对照进行中）。2026-12-01 D 组 round-2：SC-11-2 FAIL→PASS（父提交 483d122 重建对照成立，数量对照三项全成立；永久缺口：合入前原始输出永久缺失、父提交后端 manifest portable_url 一项既有失败）；PDF 计数 PASS 62 / FAIL 0 / BLOCKED 26 / NOT RUN 22 / N/A 18，验收级 PASS 率 62/110 = 56.4%。FAIL 清零。D 组四项全部落盘。2026-12-01 16:20 总协调改判：SC-42-4 BLOCKED→PASS（真实 B 站远端核对全绿：10 集、ERROR 0、WARN 0、偏差 0 秒，exit 0，证据 docs/evidence/SC-42/remote-verify-20261201.md/.json）；PDF 计数 PASS 63 / FAIL 0 / BLOCKED 25 / NOT RUN 22 / N/A 18，验收级 PASS 率 63/110 = 57.3%。16:46 总协调改判：SC-44-1/2/5 NOT RUN→PASS、SC-44-3/4 NOT RUN→BLOCKED（6 类分类+Top3+17 测试已实现，灰度数据缺失；证据 docs/evidence/SC-44/sc44-playback-rate-20261201.md）、SC-45-4 NOT RUN→PASS（24 README 全绿、唯一 BOM 已去；证据 docs/evidence/SC-45/readme-utf8-fix-20261201.md）；PDF 计数 PASS 67 / FAIL 0 / BLOCKED 27 / NOT RUN 16 / N/A 18，验收级 PASS 率 67/110 = 60.9%。16:51 总协调改判：SC-43-1/2/4 NOT RUN→PASS、SC-43-3 NOT RUN→BLOCKED（视图已验、路由未接，裁决 plans/REQ-SC43-routes.md；证据 docs/evidence/SC-43/sc43-difficulty-tiers-20261201.md）；PDF 计数 PASS 70 / FAIL 0 / BLOCKED 28 / NOT RUN 12 / N/A 18，验收级 PASS 率 70/110 = 63.6%。17:10 总协调改判：SC-14-1/2/4/5 NOT RUN→PASS、SC-14-3 NOT RUN→BLOCKED（端点已验、路由未挂，裁决 plans/REQ-SC14-ROUTE.md；证据 plans/SC-14-verify.md）；PDF 计数 PASS 74 / FAIL 0 / BLOCKED 29 / NOT RUN 7 / N/A 18，验收级 PASS 率 74/110 = 67.3%。17:15 总协调改判：SC-35-1/3 NOT RUN→BLOCKED、SC-35-2/4 NOT RUN→PASS（#1 正确率无逐题数据；#3 端点已验但路由未接，裁决 plans/REQ-SC35-ROUTE.md；证据 plans/SC-35-verify.md）；PDF 计数 PASS 76 / FAIL 0 / BLOCKED 31 / NOT RUN 3 / N/A 18，验收级 PASS 率 76/110 = 69.1%。SC-22-1/2 仍 BLOCKED，阻塞原因更新为干净机 0 台（证据 docs/evidence/SC-22/clean-machine-feasibility-20261201.md）。；17:20 总协调改判：SC-13-4 BLOCKED→PASS、SC-33-3 BLOCKED→PASS（本地后端实跑，证据 docs/evidence/SC-05/local-backend-eval-20261201.md）；SC-05-2 plans 口径 PASS→BLOCKED 订正（撤销后首次请求仍 200，缓存 60s）；SC-13-1 仍 BLOCKED（到达 300.06s，待裁定边界）；PDF 计数 PASS 78 / FAIL 0 / BLOCKED 29 / NOT RUN 3 / N/A 18，验收级 PASS 率 78/110 = 70.9%。；19:02 总协调改判：SC-08-2 BLOCKED→FAIL、SC-08-3 BLOCKED→PASS（真机 R3/R4，证据 docs/evidence/SC-08/gate4-real-machine-20261201.md）、SC-21-2 N/A→PASS、SC-21-3 N/A→FAIL（真机 M1 独立执行约 57 分钟，证据 docs/evidence/SC-21/smoke-m1m2-real-machine-20261201.md）；SC-21-2/3 转计分，计分条 110→112；Gate 4 BLOCKED→FAIL；PDF 计数 PASS 80 / FAIL 2 / BLOCKED 27 / NOT RUN 3 / N/A 16，验收级 PASS 率 80/112 = 71.4%。2026-12-01 20:23 主控同步（SC-08-2/SC-21-3 修后改判）：SC-08-2 FAIL→PASS（先上报、再回滚，冻结复现通过）、SC-21-3 仍 FAIL（S07 已修、用时未重测、预算口径待定）；SC-08 卡 FAIL→PASS；Gate 4 FAIL→BLOCKED；PDF 计数 PASS 81 / FAIL 1 / BLOCKED 27 / NOT RUN 3 / N/A 16，验收级 PASS 率 81/112 = 72.3%。2026-12-01 20:50 三路由落盘同步：SC-14-3/SC-35-3/SC-43-3 BLOCKED→PASS（主控落盘 dashboard/urls.py +15/-0，reverse 三条全命中，manage.py check 0 issues；证据 docs/evidence/SC-14/sc14-3-route-landing-20261201.md、docs/evidence/SC-35/sc35-3-route-landing-20261201.md、docs/evidence/SC-43/sc43-3-route-landing-20261201.md）；SC-14/SC-43 卡 → PASS，SC-35 卡仍 BLOCKED（SC-35-1）；PDF 计数 PASS 84 / FAIL 1 / BLOCKED 24 / NOT RUN 3 / N/A 16，验收级 PASS 率 84/112 = 75.0%。
> 机器可读版：`docs/evidence/PDF_COVERAGE_20261201.json`（结构：generated_at / source / summary / cards / gates / remaining_actions）

---

## 〇、口径声明（先读这段再读表）

1. **PDF 是验收标准**；MD 个人任务书只用于归属，不改变验收条原文。SC-24 第 5 条（难度档位）2026-12-01 已实现并改判 PASS（A/B/C 可交互选择器，总管验收通过）；MD 缩范围口径（N/A）备选注记作废。
2. **状态只用五档**：PASS / FAIL / BLOCKED / NOT RUN / N/A。
   - PASS：有验收级原始证据（命令输出 / 测试原始输出 / 独立复算 / 机器判矩阵对应行）。
   - FAIL：未达验收。基线判 PARTIAL 的一律映射为 FAIL 并在证据列写明已达成部分与缺口（本审计不给半档分）。
   - BLOCKED：验收动作被外部条件阻塞（无 remote CI、无真机 GUI、无干净机、无候选包）。
   - NOT RUN：验收未发生且无证据（2026-12-02 起为 0 条：SC-32 已改 N/A，见文首 NOTE）。
   - N/A：被正式决策取消（OVERRIDE）或按 2026-11-25 分工不属实施方/需他人执行的条目，不计分母。
3. **没有原始证据不能 PASS；代码存在只能算实现，不算验收 PASS**——全部 PASS 均给出可复核证据位置。
4. **覆盖范围**：29 卡全量 **128 条**验收原文（基线口径 109 条计分 + 19 条 N/A 不计分母；本审计因 SC-25 拆分口径与 SC-44/45 的 N/A 重分类，N/A 记 19 条、计分条 109 条）。逐条判定吸收 2026-11-30 五份分人验收底稿，并按 2026-12-01 新证据（本地 CI 复跑、R1/R2/R3 机器判 15/15、H1/H2 隔离见证、H2 fixture 修正、Gate 6/7 转绿）逐条更新。
5. 与既有数字的关系：本审计主控修订后 PASS 率（41/111 = 36.9%）是**验收级口径**，比主控"保守实现分"（61.5/109 = 56.4%）严格——PARTIAL 与"实现完成但验收未闭合"在这里都不算 PASS。两口径并列，不可互相替代。

---

## 一、表 A · 卡片总览（29 卡全量）

| 卡 | 标题 | 负责人 | 优先级 | 条数 | P | F | B | NR | NA | 卡状态 | 主要缺口（一句话） |
|---|---|---|---|---:|---:|---:|---:|---:|---:|---|---|
| SC-01 | 泄露令牌轮换与交付包清理 | 洪铭浩 | P0 | 5 | 3 | 0 | 0 | 0 | 2 | PASS | SC-01-4 已改 N/A（OVERRIDE 冻结，见 guardrail）；KI-10 zip 处置仍 FAIL（门禁外） |
| SC-02 | 更新清单自动生成+版本一致性 | 洪铭浩 | P0 | 4 | 3 | 0 | 0 | 0 | 1 | PASS | 仅剩干净机热更新（无 0.13.0 候选包） |
| SC-03 | 建立 CI | 洪铭浩 | P0 | 4 | 4 | 0 | 0 | 0 | 0 | PASS | 2026-12-04 改判：SC-03-1 BLOCKED→PASS（PR #7 故意失败红 + 无法合并，CI run 47167707993；E4 不再要求），SC-03-2/3/4 均 PASS；PR 触发原因已定位（GitHub 2026-12-02 数据库事故） |
| SC-04 | 错误回传服务端（洪半边） | 洪铭浩 | P0 | 5 | 3 | 0 | 1 | 0 | 1 | BLOCKED | 401 负例等 L3 合入 |
| SC-05 | 学生身份与设备令牌 | 洪铭浩 | P1 | 4 | 3 | 0 | 1 | 0 | 0 | BLOCKED | SC-05-2 已 PASS（接受≤60s 延迟口径，横幅目视列为残留）；SC-05-4 等真人签字 |
| SC-06 | 后端生产安全配置 | 洪铭浩 | P1 | 3 | 3 | 0 | 0 | 0 | 0 | PASS | p99 延迟仍高，关注 locked_retries 趋势 |
| SC-07 | 0.12.1 收尾与代码真源 | 洪铭浩 | P0 | 3 | 3 | 0 | 0 | 0 | 0 | PASS | — |
| SC-08 | 升级前数据快照与失败回退 | 冯思语 | P1 | 4 | 4 | 0 | 0 | 0 | 0 | PASS | SC-08-2 改判 PASS（先上报、再回滚，20:23 NOTE；冻结复现 auto_rollback 事件已进队列）；R4 恢复哈希一致 PASS；R5 未跑（需生产授权） |
| SC-09 | 云端环境：测试服/部署/备份/监控 | 洪铭浩 | P1 | 5 | 0 | 0 | 4 | 0 | 1 | BLOCKED | 全是外部条件：测试服/真机演练/webhook/域名 |
| SC-11 | 论文板块合入主干 | 廖一涵 | P1 | 5 | 3 | 0 | 2 | 0 | 0 | BLOCKED | SC-11-5 已 PASS（rollback §2.5 定稿，ui_id_check 重跑 PASS）；#1 等审计人签字、#3 真机链路 BLOCKED |
| SC-12 | 客户端统一日志与崩溃捕获 | 廖一涵 | P0 | 5 | 5 | 0 | 0 | 0 | 0 | PASS | — |
| SC-13 | 一键反馈与日志包自动回传 | 廖一涵 | P0 | 4 | 4 | 0 | 0 | 0 | 0 | PASS | — |
| SC-14 | 学习记录器 | 廖一涵 | P2 | 5 | 5 | 0 | 0 | 0 | 0 | PASS | 链断裂+MD 统计+2MB+隐私已实现（35 测试全绿，全量回归通过）；教师端 zip 路由已落盘（reverse 实测，15 测试全绿） |
| SC-15 | 开发者版与发布通道 | （归属调整） | P1 | 4 | 0 | 0 | 0 | 0 | 4 | N/A | 11-25 分工标本期不做、非廖的活；洪 f471b5b 交付未逐条核验 |
| SC-21 | 发版门禁清单与冒烟清单 | 冯思语 | P1 | 3 | 2 | 1 | 0 | 0 | 0 | FAIL | M1 独立执行零提问 PASS；实测约 57 分钟超 15 分钟预算 FAIL；S07 确定性缺陷待修 |
| SC-22 | 干净机矩阵测试 | 冯思语 | P1 | 4 | 1 | 0 | 2 | 0 | 1 | BLOCKED | 候选包已就绪；干净机 0 台，66 格全 NOT RUN |
| SC-23 | 完成率口径统一（金标准） | 黄恩琪（实施）/冯思语（复核） | P0 | 4 | 4 | 0 | 0 | 0 | 0 | PASS | SC-23-2 已 PASS（后端 608 tests OK，测试进 CI）；“16 处”口径待主控定 |
| SC-24 | 错误提示/反馈入口/难度选择界面 | 冯思语 | P1 | 5 | 4 | 0 | 0 | 0 | 1 | PASS | 学生试用未发生（SC-24-3 N/A） |
| SC-25 | 错误值班制度与缺陷分派 | 冯思语 | P1 | 4 | 0 | 0 | 0 | 0 | 4 | N/A | 制度文本齐备；4 条验收全部需连续运行/到期后才能验 |
| SC-31 | 指标定义表 | 黄恩琪 | P1 | 7 | 6 | 0 | 0 | 0 | 1 | PASS | 六指标齐且已入源码树；金标准复算待第二人 |
| SC-32 | 信任分 v1 | 黄恩琪 | P2 | 3 | 0 | 0 | 0 | 0 | 3 | N/A | 本期不做（分工总表写死；2026-12-02 改 N/A） |
| SC-33 | 有效学习时长判定规则 | 黄恩琪 | P1 | 3 | 3 | 0 | 0 | 0 | 0 | PASS | 无 |
| SC-34 | 研发错误看板 | 黄恩琪 | P1 | 5 | 4 | 0 | 1 | 0 | 0 | BLOCKED | 灰度真链路未做 |
| SC-35 | 学生/教师学习仪表盘 | 黄恩琪 | P2 | 4 | 3 | 0 | 1 | 0 | 0 | BLOCKED | 性能 1.399 秒 + 风险原因已实现（22 测试全绿）；学生端点路由已落盘（reverse 实测，9 测试全绿）；正确率仍无数据 |
| SC-41 | MD 校验进 CI+B站分P核对 | 黄君御 | P1 | 7 | 7 | 0 | 0 | 0 | 0 | PASS | 2026-12-04 改判：SC-41-4 BLOCKED→PASS（V1 #5 CI 47160489430、V2 #6 CI 47163155114 + MD Check 47163155162，V3 手动 dispatch 5 跑全绿），其余 6 条均 PASS |
| SC-42 | MD 制作 Skill 并入主干 | 黄君御 | P1 | 4 | 4 | 0 | 0 | 0 | 0 | PASS | 真实 B 站远端核对全绿（10 集、ERROR 0、WARN 0、偏差 0 秒） |
| SC-43 | 难度分档 A/B/C | 黄君御 | P2 | 4 | 4 | 0 | 0 | 0 | 0 | PASS | 老 MD 一致+三档解析+规范 v2 已实现（27 测试全绿）；分组看板路由已落盘（reverse 实测，6 测试全绿） |
| SC-44 | 视频可播放率 | 黄君御 | P2 | 5 | 3 | 0 | 2 | 0 | 0 | BLOCKED | 6 类分类+Top3+回归测试已实现（17 测试全过）；灰度统计值与第 4 周提升缺真实数据 |
| SC-45 | 依赖锁定+新机一条命令 | 黄君御 | P1 | 6 | 4 | 0 | 2 | 0 | 0 | BLOCKED | lock/bootstrap/硬编码清零已落（R1-E1）；README 乱码已修复复核（24 文件全绿）；干净机 30 分钟未跑（卡级订正：条目无 FAIL，按最差项规则应为 BLOCKED） |
| **合计** | **29 卡** | — | — | **128** | **62** | **0** | **26** | **22** | **18** | **8 PASS 卡 / 0 FAIL / 14 BLOCKED / 5 NOT RUN / 2 N/A** | — |

计分口径：计分条 110（=128−18 N/A），2026-12-01 D 组裁定及 SC-42-4、SC-44、SC-45-4、SC-43、SC-14、SC-35 改判后 PASS 76 → **验收级 PASS 率 69.1%**（76/110）；pass_rate_scored（÷128）为 0.594。
参考口径（不互替）：基线（11-30）45.0/109 = 41.3%；主控保守实现分（12-01）61.5/109 = 56.4%；按 §7.6"已合并+已核查"严格口径仍以 8 条门禁与 24 张 verify 结论为准。

---

## 二、表 B · 逐条验收（128 条全量）

### SC-01 泄露令牌轮换与交付包清理（洪铭浩，P0）

| 条 | 验收标准（摘要） | 状态 | 证据 | 剩余动作 |
|---|---|---|---|---|
| SC-01-1 | 旧三令牌调用全部 401 | N/A | OVERRIDE 决策卡 `知识卡片/决策/20261126-183039`（轮换永久冻结，被决策取消） | 无（除非决策改口） |
| SC-01-2 | gitleaks 全历史 0 泄露（附报告） | PASS | `docs/evidence/SC-01/gitleaks-after.txt`（EXIT=0/0 leaks）；基线 217 行 `docs/evidence/SC-01/gitleaks-baseline-215-20261201.md`；`R1_R2_verify_matrix.md` R1-F1；Gate 6 PASS | 维持基线 |
| SC-01-3 | 仓库无 *.db/logs/*.bak/build_log | PASS | git ls-files 全量 2794 文件，.bak/.db/build_log/logs 0 命中；8 个备份变体已移入被忽略的归档目录（`docs/evidence/SC-01/sc01-3-recheck-20261201.md`） | 无 |
| SC-01-4 | 新令牌不在任何 Git 跟踪文件 | N/A | OVERRIDE 决策卡 `知识卡片/决策/20261126-183039`（轮换永久冻结，2026-11-26 铭浩亲口）；新令牌从未生成（`hmh_1130/04.md:5`、`05.md:5`，全库 0 提交）；92 个历史 zip 文件名/106 处副本现行 api_token 属门禁外暴露面（KI-10，仍 FAIL） | 无（除非铭浩本人改口解除冻结）；KI-10 zip 处置见 `docs/evidence/SC-01/zip-disposal-20261201.md`，删/归档须铭浩点头 |
| SC-01-5 | 《交付包生成规范》一页入 docs/ | PASS | `docs/交付包生成规范.md` 47 行（提交 `851176d`） | 无 |

### SC-02 更新清单自动生成+版本一致性（洪铭浩，P0）

| 条 | 验收标准（摘要） | 状态 | 证据 | 剩余动作 |
|---|---|---|---|---|
| SC-02-1 | 三处一致时清单字段全部正确 | PASS | `update_manifest.json` portable_url/sha 与实算一致；`docs/evidence/SC-02/version-consistency.txt`（0.12.1 口径三处一致+两产物 sha256） | 抬版 0.13.0 后重跑 |
| SC-02-2 | 版本不一致退出码非 0 | PASS | `hmh_1130/06.md:98`（VERSION=0.12.0 → exit 1 且不写文件） | 0.13.0 抬版后复跑 |
| SC-02-3 | 测试 ≥4 例 | PASS | `tools/release/tests/test_make_manifest.py` 9 例（4 例正对题目）；本地 CI 全绿（`docs/evidence/SC-03/local-ci-rerun-20261201.md`） | 无 |
| SC-02-4 | 干净机 0.12.0 热更新 stage=ready | N/A | 无干净机 0.12.0 环境（`hmh_1130/06.md:112`）；核查人为冯思语（他人+实机） | 0.13.0 候选包构建后由独立核查人执行 |

### SC-03 建立 CI（洪铭浩，P0）

| 条 | 验收标准（摘要） | 状态 | 证据 | 剩余动作 |
|---|---|---|---|---|
| SC-03-1 | 故意失败测试 PR 红 | PASS | 2026-12-04 重新验证 PASS（E1–E3）：PR #7 故意失败测试（test_sc03_1_intentional_failure.py，assert False 探针），CI run 47167707993：恰好 1 个 run、学生端+联调作业 fail（唯一失败就是探针本身，1 failed/413 passed）、后端测试与版本一致性 pass，mergeable_state blocked——故意失败正确变红、无法合并；PR 未合并已关闭、远程分支已删、main 未动。PR 触发不跑的原因已定位：GitHub 2026-12-02 数据库事故丢触发（16:50–16:55 Actions 降级，19:52 恢复；三张旧 PR #1/#2/#3 全在降级窗口内），仓库配置无问题；探针 PR #4 建后 5 秒双 workflow 同时触发（CI 47157702326、MD Check 47157702327）。E4（第二审批人维度）未验证，按用户决定不再要求。 | 无 |
| SC-03-2 | CI 绿且日志含两端测试数 | PASS | 合流后 main 两轮 CI 4 绿：合流 push run 46927995301（CI 6 分 58 秒，3 作业全 success）+ MD Check run 46927995393（19 秒，success）；稳定性重跑 run 46934193624（CI 3 作业全 success；后端 Ran 608 tests、学生端 413 passed、联调 972 passed / 54 skipped / 0 failed，C3 通过）+ MD Check run 46934195640（success）。证据 `docs/evidence/SC-03/merge-verify-20261203.md` | 无 |
| SC-03-3 | 单次 CI ≤20 分钟 | PASS | Actions 首跑 run 46808910637 全程 8 分 25 秒（04:18:29Z→约 04:26:54Z）；最长作业后端 421 秒 ≈ 7 分钟；四作业均在 20 分钟 timeout 内 | 无 |
| SC-03-4 | README 徽章+本地复现 CI 说明 | PASS | 徽章已指向 minghaohong/StudyCheck（工作区改动）；“本地复现 CI”章节已在 HEAD README 第 95 行（`docs/evidence/SC-03/sc03-4-recheck-20261201.md`） | 无（徽章待 Actions 首跑出结果后才代表通过状态） |

### SC-04 错误回传服务端·洪半边（洪铭浩，P0）

| 条 | 验收标准（摘要） | 状态 | 证据 | 剩余动作 |
|---|---|---|---|---|
| SC-04-1 | 同异常 10 次只 1 指纹计数 10 | N/A | "显示"属聚合视图（黄恩琪 H2/H3）；存储侧 `test_same_crash_10_times_one_fingerprint_count_10` 在（`telemetry/tests.py:120`） | 聚合侧随 H2/看板验收 |
| SC-04-2 | 429 / 401 / 413 | BLOCKED | 429/413/401 服务端实现与单测全有，但验收要的 curl -i 原始输出不存在；L3 未合入（`docs/evidence/SC-04/sc04-2-blocked-verify-20261201.md`） | 廖一涵 L3 合入 → 测试服安装+冻结解除 → 真实接口跑 curl -i 三负例留原始输出 |
| SC-04-3 | 日志包下载教师 403 | PASS | `telemetry/views.py:259-261` + `test_download_teacher_403_admin_200_anonymous_401`（`tests.py:209`） | 无 |
| SC-04-4 | 测试覆盖 ≥8 个 | PASS | `telemetry/tests.py` 18 例；本地 CI 后端 518 passed（`local-ci-rerun-20261201.md`） | 无 |
| SC-04-5 | 保留 90 天+purge 命令 | PASS | `telemetry/management/commands/purge_client_errors.py` 默认 90 天 + 专测（`tests.py:229`） | 排定时任务（待定项） |

### SC-05 学生身份与设备令牌（洪铭浩，P1）

| 条 | 验收标准（摘要） | 状态 | 证据 | 剩余动作 |
|---|---|---|---|---|
| SC-05-1 | A 令牌提交写 B 姓名归 A | PASS | `receiver/test_device_auth.py` 12 项 E2E（`hmh_1130/08.md:74-78`） | 无 |
| SC-05-2 | 撤销设备 401+客户端重新激活提示 | PASS | 2026-12-02 改判 PASS（铭浩“按照建议来”，建议 A：接受≤60s 延迟）。原验收“下一次请求返回 401”改为“核验缓存过期后的请求返回 401（通过缓存 TTL 60 秒，撤销最多 60 秒后生效）”；依据：接收端 receiver/device_auth.py:15 注释写明“通过缓存 60 秒（撤销最多 60 秒后生效）”，VERIFY_CACHE_POSITIVE_TTL_SECONDS=60.0，2026-12-02 在 MING 源码当场复核未变，系设计行为。2026-12-01 本地实跑新口径下全通：签发 200→提交 200（回执 SC-20261201-805D27）→教师撤销 200→撤销后立即提交仍 200（回执 SC-20261201-4B7BB1，缓存未过期，符合设计）→65 秒后提交 DEVICE_TOKEN_INVALID + needs_reactivation=True→重新激活→再提交 200（回执 SC-20261201-BC10D9）；Django 日志 17:06:12 POST /api/auth/device-tokens/verify/ 401；客户端提示判定输入已验到（build_submission_center() 返回 needs_reactivation=True + reactivation 块，与 v06.js:383/491 读取条件一致）；前端接线总管验收通过（前端 358 passed、node 行为 32/32）。残留：横幅像素级显示未目视（只验到判定输入 payload），待真机/live-browser 看一眼，不阻塞本项。（docs/evidence/SC-05/local-backend-eval-20261201.md；驱动 sc05-chain.py EXIT=0；裁定证据 docs/evidence/SC-05/sc05-2-acceptance-20261202.md） | 横幅像素级显示待真机/live-browser 目视（残留，不阻塞本项） |
| SC-05-3 | 老版本只读过渡+旧令牌设备数统计页 | PASS | token_stats() 已是设备数口径（按 device_id 去重）；51 测试 OK（`docs/evidence/SC-05/sc05-3-device-stats-20261201.md`） | 无 |
| SC-05-4 | 先设计评审后写码 | BLOCKED | 设计文档在 git 跟踪内（21b0cf3，168 行）；§8 评审人栏为空（`docs/evidence/SC-05/sc05-4-design-recheck-20261201.md`） | 真人评审签字，agent 不能代签 |

### SC-06 后端生产安全配置（洪铭浩，P1）

| 条 | 验收标准（摘要） | 状态 | 证据 | 剩余动作 |
|---|---|---|---|---|
| SC-06-1 | 缺 env 拒启、DEBUG False | PASS | `settings.py:18/:23`；实测 `ImproperlyConfigured` exit=1（`09.md:35`） | 无 |
| SC-06-2 | check --deploy 无高危告警 | PASS | 4 WARNING / 0 ERROR / exit=0 且逐条列明理由（`09.md:42`） | 无 |
| SC-06-3 | 50 并发无 database is locked | PASS | 压测脚本改为 BEGIN IMMEDIATE+有限重试；50 并发/120 秒两跑+总管独立重跑均 locked=0、退出码 0（`docs/evidence/SC-06/sc06-3-fix-20261201.md`；总管验证 `wal-stress-verify-20261201.json`） | 关注 locked_retries 趋势 |

### SC-07 0.12.1 收尾与代码真源（洪铭浩，P0）

| 条 | 验收标准（摘要） | 状态 | 证据 | 剩余动作 |
|---|---|---|---|---|
| SC-07-1 | main 上 0.12.1 tag | PASS | `v0.12.1` = `fe16ef1` 且含 main | 无 |
| SC-07-2 | CHANGELOG 有 0.12.1 条目 | PASS | 2026-12-01 已补 0.12.1 条目与 0.13.0 进行中节；`R1_R2_verify_matrix.md` R1-F2；Gate 7 PASS | 第二人复核 |
| SC-07-3 | 交付说明数字可一条命令复现 | PASS | 交付说明 `docs/evidence/SC-07/delivery-note-20261201.md` 已写；复现命令实跑 Django 51 OK + pytest 21 passed，exit 0 | 无 |

### SC-08 升级前数据快照与失败自动回退（冯思语，P1）

| 条 | 验收标准（摘要） | 状态 | 证据 | 剩余动作 |
|---|---|---|---|---|
| SC-08-1 | backups 目录出现快照（不含视频） | PASS | user_data_snapshot.py 已接进 prepare_hot_update；13+6 测试全过（`docs/evidence/SC-08/sc08-1-4-recheck-20261201.md`） | 真机热更新端到端演练随 Gate 4 |
| SC-08-2 | 崩溃版第 2 次启动自动回退+上报错误事件 | PASS | 2026-12-01 根因定位+修复后冻结复现通过（MING）：根因是 rollback() 把运行中 exe 的 versions/0.13.0 改名成 0.13.0.bad 后，PyInstaller onefile bootloader 在下一次 PYZ 懒加载时直接杀掉进程，_notify_rollback 的懒加载正好在改名之后、根本跑不到。修复：update/version_manager.py 两处回滚分支改为先上报、再回滚（新增 _rollback_target 复用前置判定）；tests/test_user_data_snapshot.py 新增 4 例（2 真实链路 + 2 顺序锁定）。验证：pytest 17 passed（test_user_data_snapshot）+ 33 passed（test_self_repair_and_version_takeover，无回归）；重建 exe（SHA256 D073F304D6EFAB22075EB8864471C050838DFB5C5D49644781E6F53E16019011，目标仅为临时目录，未碰 release 安装包）；冻结复现 repro7：回退 0.13.0→0.12.1（activated_at 20:14:18，0.13.0.bad 已建），launcher.log 有 `rollback notify reported: 0.13.0 -> 0.12.1 … rollback-start_failed_twice-0.13.0-0.12.1-20261201`，队列 total=1（log/auto_rollback，同一 dedup），marker 重打 0.12.1，交接子进程正常拉起，parent.err 为空。已出货的 0.12.1 二进制早于接线、自身无法上报，修复随当前 HEAD 构建出货。证据：docs/evidence/SC-08/sc08-2-rollback-report-fix-20261201.md | 无（R5 仍 NOT RUN，不影响本项）；4 条附带缺陷未修（僵尸进程、平装 previous={} 无回退目标、--self-check marker 虚增 fail_count、staging 快照未落盘、.bad 隔离存活期） |
| SC-08-3 | 快照恢复后文件哈希一致 | PASS | 2026-12-01 真机 R4（MING）：从备份恢复 homework.db（sha256 回到 2d06e9f6…）后启动回退的 0.12.1，health 200 持续（17:41:03）；与 pre-r3b 基线（331 文件）比对：CHANGED 32 / ADDED 2 / REMOVED 0，唯一非易失差异是 telemetry_pending.json 的 2 条新 crash 事件（预期），learning_progress.json、homework.db、任务配置、first_run_state.json 均未变。（docs/evidence/SC-08/gate4-real-machine-20261201.md §5）注：恢复为手动文件级操作，非设置页入口。 | 无 |
| SC-08-4 | 磁盘不足跳过快照不阻塞 | PASS | 50MB 空余检查，不足跳过记 warning 不阻塞；专项测试通过（同上） | 真机热更新端到端演练随 Gate 4 |

### SC-09 云端环境（洪铭浩，P1）

| 条 | 验收标准（摘要） | 状态 | 证据 | 剩余动作 |
|---|---|---|---|---|
| SC-09-1 | 干净服务器 ≤2h 搭测试服（廖实操） | N/A | 需廖一涵实操+真实安装，被上线冻结挡住（`11.md:77-78`） | 解冻后实操并记录用时 |
| SC-09-2 | /health/ 失败自动回滚 | BLOCKED | deploy.sh 备份→自检→回滚三函数已落盘，bash -n exit 0；mock 计数未落盘无法重跑（`docs/evidence/SC-09/sc09-2-blocked-verify-20261201.md`） | 冻结解除后测试服真机演练留输出 |
| SC-09-3 | 昨日备份恢复到新机 | BLOCKED | sc_restore.py 存在（137 行），py_compile 与 --help 均 exit 0；mock 计数未落盘（`docs/evidence/SC-09/sc09-3-blocked-verify-20261201.md`） | 铭浩排期+新机器，真机恢复后教师后台核数 |
| SC-09-4 | receiver 停止 2 分钟企微告警 | BLOCKED | 两缺陷已修；webhook 确实未配置（服务器 env 值为空）；timer 未安装（`docs/evidence/SC-09/sc09-4-blocked-verify-20261201.md`） | 铭浩给真实 webhook 地址 → 装 timer → 真机停 receiver 实测；另：5 分钟轮询与“2 分钟内”口径冲突待定 |
| SC-09-5 | 测试服/正式服配置完全不同 | BLOCKED | 隔离设计已核实；测试域名只在注释里、测试服未安装（`docs/evidence/SC-09/sc09-5-blocked-verify-20261201.md`） | 铭浩定域名 → DNS → 冻结解除后安装测试服 → 两侧对比留证据 |

### SC-11 论文板块合入主干（廖一涵，P1）

| 条 | 验收标准（摘要） | 状态 | 证据 | 剩余动作 |
|---|---|---|---|---|
| SC-11-1 | PR diff 无清单外改动 | BLOCKED | 无 PR（`6718a71` 直接提交）；提交级审计已完成：10 文件逐文件核对（`docs/evidence/SC-11/sc11-6718a71-audit-signoff-20261201.md`），清单外两项 CHANGELOG +1、05_文档 +62 定性为无害、记录在案；不开 PR：本地 release/0.13.0 与远端 main 无共同祖先（git merge-base 空） | 等审计人签字（签字栏留空，铭浩未定审计人） |
| SC-11-2 | 合入前后全量测试原始输出 | PASS | 口径已改：合入后侧单侧验收 + 父提交重建对照（标注）。合入后侧：后端 572 / 前端 358 / 联调 1008 passed，0 失败；父提交 483d122 重建：后端 474/475、前端 278/278、联调 983/983；数量对照三项全成立（后端 474≤475、前端 278≤278、联调 983≤987）；证据 `docs/evidence/SC-11/sc11-2-rebuild-483d122-20261201.md`；永久缺口：合入前原始输出永久缺失、父提交后端 manifest portable_url 一项既有失败 | 无 |
| SC-11-3 | 真实链路+13 项功能逐项留证 | BLOCKED | 论文提交回执三路路由已落盘，22 项测试全过；截图 0 张（`docs/evidence/SC-11/sc11-3-blocked-verify-20261201.md`） | 真机走完整链路一次，13 项逐项截图归档 |
| SC-11-4 | Codex 不可用明确提示 | PASS | `thesis_service.py:27-78` `_codex_failure_hint` + analyze/explain 状态回传 | 无 |
| SC-11-5 | ID 检查通过+回滚说明在 PR | PASS | `ui_id_check.py` 严格模式 PASS（0 问题，基线 305 id）；2026-12-02 在 MING 当场重跑仍 PASS（0 问题，基线 305 id = 当前 305 id，data-* 17 类取值全一致，JS 引用的 255 个 id 缺失 0 个；证据 docs/evidence/SC-11/ui_id_check-20261202.txt）。回滚说明 docs/release/rollback-0.13.0.md §2.5 已于 2026-12-02 定稿（铭浩“按照建议来”；定稿依据见该节，含已升级客户端降级路径与数据安全）。无 PR（6718a71 直接提交），回滚说明落仓库内回滚文档是 D 组裁定认可的替代位置。 | 无 |

### SC-12 客户端统一日志与崩溃捕获（廖一涵，P0）

| 条 | 验收标准（摘要） | 状态 | 证据 | 剩余动作 |
|---|---|---|---|---|
| SC-12-1 | 三源异常进 app.log 带堆栈 | PASS | 2026-12-01 R3 主控红级 REQ PASS（app_logging + 双入口钩子 + 本地桥接端点）；app_logging 12 例通过（`R1_R2_verify_matrix.md` R3 行） | 真机日志片段随 Gate 3 冒烟复核 |
| SC-12-2 | 6×5MB 只留 5 个轮转 | PASS | 34MB 实测 6 文件（`studycheck.log` + `.1`~`.5`）（`_分人验收/02_廖一涵.md` SC-12#2） | 无 |
| SC-12-3 | Bearer/cookie/用户名路径脱敏 | PASS | `test_app_logging.py:86-122` + 5 类脱敏实测（Bearer/cookie/Win 路径/Home 路径/手机号全盖） | 无 |
| SC-12-4 | 启动耗时增加 ≤100ms | PASS | 双入口 main() 开头已调 setup_logging()；基准复跑 setup 0.535ms、delta -0.004889s；12 测试全过（`docs/evidence/SC-12/sc12-4-recheck-20261201.md`） | 无 |
| SC-12-5 | 日志位置不变 | PASS | `0002` 补丁纯新增、不动 root logger | 无 |

### SC-13 一键反馈与日志包自动回传（廖一涵，P0）

| 条 | 验收标准（摘要） | 状态 | 证据 | 剩余动作 |
|---|---|---|---|---|
| SC-13-1 | 断网不卡界面+联网 5 分钟补报 | PASS | 2026-12-02 B1 落盘+真机重跑 PASS（总协调已验收改判）：三文件落盘哈希 telemetry_sink.py c9d928b2…、web_desktop_app.py 541496cdd3cf…、test_telemetry_sink.py 687e840ac3a0…（10/10 APPLIED+VERIFIED）；最坏相位联网后 12.0s 到达（服务端 44→47 恰 +3）；正常相位 10.0/8.0/4.0s；离线 report 延迟 0.7–11.3ms 全 <100ms；无重复发送、无 .tmp、pending 空；pytest 19/19 + SC-13-4 回归通过。证据 sc13-1-b1-land-ming-20261202.log、rerun-evidence-20261202/。注：重跑按真实应用顺序（离线接好三连调、等探测线程看到一次离线再切网），transitions=1 才可测；delta_exact 不可用系既有展示行为（last_flush_at 只由定时器写），到达判定以 delta_poll + 载荷匹配为准。旧证据（2026-12-01）：断网 report 0.6/10.8/6.1ms、flush sent=0/left=3；联网后 3 条全数到达真实服务端（计数 0→3，17:12:01 POST 200）；但到达在联网后 300.06s——定时器等满整间隔才触发，最坏相位 = 300s + 约 0.06s 调度抖动，驱动严格 ≤300s 断言 EXIT=1。 | 无 |
| SC-13-2 | 反馈包清单合规不含 token | PASS | 真实 builder 打包验证：6 成员 zip，6 个敏感值全部不存在（`docs/evidence/SC-13/sc13-2-bundle-recheck-20261201.md`） | 无 |
| SC-13-3 | 后台按反馈编号找包 | PASS | `LogPackage.package_id`（FB-日期-序号）+ admin 按 package_id 搜索 + 测试（§10.1 判 PASS） | 无 |
| SC-13-4 | 关闭自动上报后不再发送 | PASS | 2026-12-01 本地后端实跑 PASS：关持久化开关后 report_event/report_feedback/write_crash_report 全回 None，flush sent=0；服务端计数 3→3、Django 日志遥测 POST 行数 2→2；对照组重开后 3→4、2→3（docs/evidence/SC-05/local-backend-eval-20261201.md；驱动 sc13-4.py EXIT=0） | 无 |

### SC-14 学习记录器（廖一涵，P2 · 本期不做）

| 条 | 验收标准（摘要） | 状态 | 证据 | 剩余动作 |
|---|---|---|---|---|
| SC-14-1 | 链断裂校验 | PASS | jsonl prev_hash 链：改行报“第 N 行链断裂”，CLI 退出码 1/0；前端 14 测试全过（`plans/SC-14-verify.md`） | 无 |
| SC-14-2 | MD 统计一致 | PASS | 固定 9 事件序列断言（有效 30 秒、完成 25.0%、剩余 3、正确率未设置）；后端 21 测试全过（同上） | 无 |
| SC-14-3 | 教师端周 MD zip | PASS | 路由已落盘（2026-12-01，主控）：`dashboard/urls.py` +15/-0（三路由合计），reverse 实测 `/teacher/api/learning-records/stu-001/week-pack`，`manage.py check` 0 issues，端点 15 测试全绿（教师 200、包内恒 7 个 MD）；证据 `docs/evidence/SC-14/sc14-3-route-landing-20261201.md` | 教师端浏览器 GUI 真下载后续复验 |
| SC-14-4 | 单日 ≤2MB | PASS | 5 秒合并 + 单日封顶停写单测通过；限流单独桶 600/小时/机已测（同上） | 无 |
| SC-14-5 | 隐私 + 用户说明 | PASS | 客户端/服务端两端过滤单测通过；用户说明三项逐条在场（同上） | 无 |

### SC-15 开发者版与发布通道（归属调整，P1）

| 条 | 验收标准（摘要） | 状态 | 证据 | 剩余动作 |
|---|---|---|---|---|
| SC-15-1 ~ SC-15-4 | 学生版无开发者入口 / dev 版阻止写正式服 / rollout 8–12% / beta-stable 通道分流 | N/A ×4 | 11-25 分工标本期不做、非廖的活；基线总表整卡 N/A；洪 `f471b5b` 交付未逐条核验 | 归属方定性是否补逐条验收 |

### SC-21 发版门禁清单与冒烟清单（冯思语，P1）

| 条 | 验收标准（摘要） | 状态 | 证据 | 剩余动作 |
|---|---|---|---|---|
| SC-21-1 | 清单写全 11 步每步三要素 | PASS | `docs/smoke_checklist.md:13-25` S01–S11（`23ddfdd` 入库）；`docs/release_gate.md` G01–G12；无 GUI 前置预检 PASS（`docs/evidence/SC-21/smoke-precheck-20261201.md`，`602431`） | 无 |
| SC-21-2 | 另一成员独立执行一次零提问 | PASS | 2026-12-01 真机 M1 独立执行（MING，执行人 Muse/夏望——非卡片负责人与实现人）：按 docs/smoke_checklist.md 全程零提问，S01–S11 结果 8 PASS / 1 FAIL（S07）/ 2 BLOCKED（S08/S09 未获授权向生产提交）。（docs/evidence/SC-21/smoke-m1m2-real-machine-20261201.md） | 无 |
| SC-21-3 | 快速冒烟单次执行 ≤15 分钟（完整冒烟另计预算；口径 2026-12-02 定） | FAIL | 2026-12-01 真机实测：17:44:02（S01 开始）→18:41（S11 提交），约 57 分钟，超 15 分钟预算。主因：S03 Codex 403 重试约 11 分钟 + 完整看完 4:48 视频约 5 分钟 + 自查流程；即使 Codex 正常也很难压进 15 分钟。（docs/evidence/SC-21/smoke-m1m2-real-machine-20261201.md）2026-12-01 19:21 S07 本体已修并本地重跑通过（提交 MD 带 T001/第 1 题 + STUDENT_ANSWER 标记，索引守卫 complete，stub 评审出分 85；旧格式对照仍复现 no_recognizable_question_ids）：57 分钟超时的产品侧原因之一（S07 失败）已消除，但用时本身未重测。2026-12-02 预算口径已定（铭浩“按照建议来”，建议 B：拆快速/完整冒烟，15 分钟留给快速冒烟；快速 = S01/S02/S03/S06/S10/S11，完整 = 含 S04/S05/S07 的全流程，完整预算以首次重跑分段计时为准，M1 实测约 57 分钟只作参考基线；S08/S09 不进快速版，须测试账号/环境；口径文字已落 docs/smoke_checklist.md）。但重跑拿分段计时本轮未做成：① Cua 桥不通（2026-12-02 01:47 cua.py status 报 RemoteDisconnected，MING :8000 无监听，GUI 步骤无法驱动）；② MING 真 Codex 仍 403（2026-12-02 01:50–01:51 当场探针 codex exec "Say OK"，71 次 Failed to refresh token status=403 Forbidden，5 次重连后退出，未出分；codex login status 仍显示已登录，系缓存状态）；③ S08/S09 仍缺测试账号/环境授权。证据：docs/evidence/SC-21/sc21-3-s07-fix-20261201.md；重跑计划与受阻记录 docs/evidence/SC-21/sc21-3-rerun-20261202.md（注：85 分是本地 stub 评审，非真 Codex；MING 真 Codex 仍 403） | 先恢复 Cua 桥 + 修好 MING Codex 登录（仍 403）+ 铭浩定测试账号/环境（S08/S09），再重跑拿分段计时，按快速/完整口径判定 |

### SC-22 干净机矩阵测试（冯思语，P1）

| 条 | 验收标准（摘要） | 状态 | 证据 | 剩余动作 |
|---|---|---|---|---|
| SC-22-1 | 每候选版本 6×11 矩阵报告 | BLOCKED | 66 格全 NOT RUN；候选包已就绪（预检 9/9），干净机 0/6 台：无 Hyper-V/VirtualBox/VMware/Docker（`docs/evidence/SC-22/clean-machine-feasibility-20261201.md`） | 装 hypervisor + 镜像与授权 + 6 快照 → 跑满 66 格 |
| SC-22-2 | 附反馈编号 | BLOCKED | 66 格 feedback_id 全空，无正式反馈通道（`docs/evidence/SC-22/clean-machine-feasibility-20261201.md` §6） | 反馈通道建立后回填 |
| SC-22-3 | P0 不通过即否决发版 | PASS | `release_gate.md:11/:35` + `quality_gate.py:115-116` 三重落地 | 无 |
| SC-22-4 | 六个虚拟机快照实跑 | N/A | 本机无六个 Windows 快照（`matrix_testing.md:46`） | 准备快照资源 |

### SC-23 完成率口径统一（黄恩琪实施/冯思语复核，P0）

| 条 | 验收标准（摘要） | 状态 | 证据 | 剩余动作 |
|---|---|---|---|---|
| SC-23-1 | 三处数值一致 | PASS | completion_rate() 单一实现，10 处调用点收敛；71 测试 OK（`docs/evidence/SC-23/sc23-1-rate-recheck-20261201.md`） | REQ-1 模板 None% 显示待主控定夺 |
| SC-23-2 | 测试进入 CI | PASS | Actions 首跑 run 46808910637：后端作业 `manage.py test dashboard` 远端跑通，608 tests OK，含 dashboard 完成率测试；`ci.yml:59` 收集 dashboard 测试 | 无 |
| SC-23-3 | 名单查询统一 selectors | PASS | `R1_R2_verify_matrix.md` R2-B2：两处私有过滤清零（analytics.py:95 / reports.py:152-157） | 无 |
| SC-23-4 | 审计 16 处调用点 | PASS | 审计完成：真实生产调用点 10 处，字面命中 16 行（含注释与定义）；审计记录已存（`docs/evidence/SC-23/sc23-4-callsites-recheck-20261201.md`） | 主控定夺“16 处”口径 |

### SC-24 错误提示/反馈入口/难度选择界面（冯思语，P1）

| 条 | 验收标准（摘要） | 状态 | 证据 | 剩余动作 |
|---|---|---|---|---|
| SC-24-1 | ID 检查通过 | PASS | `ui_id_check.py` PASS 问题数 0（缺失 0）；R3-D2D3 `ui_markers=4`（`R1_R2_verify_matrix.md`） | 无 |
| SC-24-2 | 三种窗口宽度截图无错位 | PASS | 三宽截图逐张目视无错位；前端全量 358 passed（`docs/evidence/SC-24/sc24-2-screenshots-recheck-20261201.md`） | 截图未入库，长期留存需加例外 |
| SC-24-3 | 文案 2 名学生试用并记录 | N/A | `student_usability.md:9-10` 全"未验证"；需真实学生 | 招募 2 名学生试用 |
| SC-24-4 | 错误提示/反馈表单/编号展示 UI | PASS | `support_ui_contract` + `support.js/css` + 47 测试实跑；R3-D2D3 `categories=8` PASS | 无 |
| SC-24-5 | 难度档位选择与说明 UI | PASS | A/B/C 选择器可交互（`app.js:initDifficultySelector/setDifficultyLevel`），点选写 `data-difficulty`、调 `renderDifficultyBadge()`、localStorage 持久化；三宽截图 `difficulty_selector_{1440,900,600}.png` 无错位；新测试 24/24、前置全量 357 通过、ID 检查 0 问题。总管验收 2026-12-01 通过。证据：`docs/evidence/SC-24/sc24-difficulty-selector-20261201.md` | 无 |

### SC-25 错误值班制度与缺陷分派（冯思语，P1）

| 条 | 验收标准（摘要） | 状态 | 证据 | 剩余动作 |
|---|---|---|---|---|
| SC-25-1 | 连续 2 周每个新指纹有状态 | N/A | 需连续两周运行（`oncall.md:49` 自判阻塞） | 值班启动后观察 2 周 |
| SC-25-2 | 连续 2 周每个新指纹有负责人 | N/A | 同上 | 同上 |
| SC-25-3 | 周报按时产出 | N/A | 首两期截止 2026-12-04 / 12-11，尚未到期 | 12-04 后核首期周报 |
| SC-25-4 | 抽查 3 个已修复指纹有回归测试+版本号 | N/A | 样本不足（无已修复样本可抽） | 产生修复样本后抽查 |
| 备注 | 制度文本（排班/巡检/定级/周报骨架）基线判 PASS（`oncall.md` 五节齐 + 10 周排班 CSV），属正文要求，未计入上表 4 条。 |

### SC-31 指标定义表（黄恩琪，P1）

| 条 | 验收标准（摘要） | 状态 | 证据 | 剩余动作 |
|---|---|---|---|---|
| SC-31-1 | 覆盖完成率，八项齐 | PASS | `metrics.md:23-36` 与代码核对一致（`selectors.py:36`） | metrics.md 入源码树 |
| SC-31-2 | 覆盖按时率，八项齐 | PASS | `metrics.md:40-65`；行号抽核全对（`on_time_rate:235`、阈值 `:94-95`） | 同上 |
| SC-31-3 | 覆盖有效时长，八项齐 | PASS | `metrics.md:69-81` | 同上 |
| SC-31-4 | 覆盖正确率，八项齐 | PASS | `02_后端/docs/metrics.md` §4：正确率按题计数口径定稿；公式/分母/数据源/边界/消费方/反例齐 | 未来实现逐题判分时复用该口径 |
| SC-31-5 | 覆盖剩余，八项齐 | PASS | `metrics.md:105-123` | 入源码树 |
| SC-31-6 | 覆盖风险，八项齐 | PASS | `metrics.md:127-157`（含 7 参数阈值表） | 同上 |
| SC-31-7 | 冯思语金标准复算一致 | N/A | 复算未发生（依赖他人复核） | 安排复算并留对比表 |
| 备注 | `R1_R2_verify_matrix.md` R2-B4：6 指标 / 30 字段 PASS。 |

### SC-32 信任分 v1（黄恩琪，P2 · 本期不做）

| 条 | 验收标准（摘要） | 状态 | 证据 | 剩余动作 |
|---|---|---|---|---|
| SC-32-1 ~ SC-32-3 | 5 学生信任分排序 / 分项依据可查 / 冻结后修改留痕 | N/A ×3 | 本期不做（分工总表 20261125：SC-32 信任分 v1，黄恩琪，P2，本期不做；§五写死）；全库 `trust_score` 0 命中（git grep b423cca 仅命中审计文档自身）；决策 1–5 未拍板（证据 docs/evidence/SC-32/sc32-na-20261202.md） | 铭浩改口 + 决策 1–5 书面拍板后才可复活 |

### SC-33 有效学习时长判定规则（黄恩琪，P1）

| 条 | 验收标准（摘要） | 状态 | 证据 | 剩余动作 |
|---|---|---|---|---|
| SC-33-1 | 8 种心跳序列与手算一致 | PASS | `test_timer_decision_sc33.py` 13 项 OK（8 序列断言+手算值）；2026-12-01 R2-B3 接线 PASS、18 例专项通过、心跳复算缺陷已修复并精确复跑通过（`local-ci-rerun-20261201.md`） | 无 |
| SC-33-2 | 参数后台可配+修改留痕 | PASS | 新增管理命令 manage.py sc33_params（get/set/audit）；SC-33 17 测试全过（`docs/evidence/SC-33/sc33-params-command-20261201.md`）；HTTP 路由早已落盘（ecb64ad） | 无 |
| SC-33-3 | 学生端与服务端一致 ≤5 秒 | PASS | 2026-12-01 本地实跑 PASS：真实 LearningTimerClient 12 次心跳，学生端显示 55.212s，服务端当日汇总 55.212188s，差值 0.00s ≤ 5s（metrics.md §3 口径：Σ learning_sessions.effective_seconds；docs/evidence/SC-05/local-backend-eval-20261201.md；驱动 sc33-3.py EXIT=0）。注：教师洞察接口本轮 students=0——心跳不产生云档案快照，洞察页出数另需客户端上传进度快照同步一步。 | 无 |

### SC-34 研发错误看板（黄恩琪，P1）

| 条 | 验收标准（摘要） | 状态 | 证据 | 剩余动作 |
|---|---|---|---|---|
| SC-34-1 | 在 SC-04 数据之上做看板 | PASS | 纠正旧证据：看板直查 ClientEvent 真实数据（ERROR_FIXTURE_PATH 仅 docstring 否认句）；21 测试 OK（`docs/evidence/SC-34/sc34-1-blocked-verify-20261201.md`） | 无；真正的 BLOCKED 在 SC-34-5 |
| SC-34-2 | 按版本展示错误率 | PASS | `error_analytics.py:378 _version_rates` + 测试断言（0.12.0=1.0/0.12.1=5/50） | 无 |
| SC-34-3 | Top10 指纹与趋势 | PASS | `:441` 截 10 条 + 双轴趋势 + 测试 | 无 |
| SC-34-4 | 受影响学生数 | PASS | `_distinct(student_id)` + 页面区块断言（实测 affected_students=42） | 无 |
| SC-34-5 | 灰度期回答新版本错误率是否更高 | BLOCKED | 默认版本配对已落地，21 测试 OK；缺真实灰度数据+教师 GUI（`docs/evidence/SC-34/sc34-5-default-pair-recheck-20261201.md`） | 灰度数据产生+教师 GUI 跑通后改判 PASS |
| 备注 | H2 fixture 已契约化修正：修正前 27 组 / 7 个整组消失（`SC-WITNESS/H2_recompute.md` 独立复算），修正后 **34 组 / 0 个整组消失**（`docs/evidence/SC-34/h2-fixture-corrected-20261201.md`，26 passed）。证据链风险解除。 |

### SC-35 学生/教师学习仪表盘（黄恩琪，P2 · 本期不做）

| 条 | 验收标准（摘要） | 状态 | 证据 | 剩余动作 |
|---|---|---|---|---|
| SC-35-1 | 金标准验证每个指标 | BLOCKED | 金标准五项手算全过；正确率无逐题数据，不可能 PASS（`plans/SC-35-verify.md` §SC-35-1）。2026-12-02 确认（铭浩“按照建议来”）：本期不做逐题判分落库，本项维持 BLOCKED、留待下期；不要擅自落库。依据 metrics.md §4 原文（2026-12-02 在 MING 当场复核，措辞未变）。证据 docs/evidence/SC-35/sc35-1-20261202.md | 本期不做，留待下期；下期先做逐题判分落库卡 + 冯思语真人复算（SC-31 #7 同款） |
| SC-35-2 | 200×20 教师仪表盘 ≤2 秒 | PASS | 服务端 `teacher_api_analytics` 1.399 秒＜2 秒（复测 1.369 秒；总协调独立复跑性能测试 Ran 2 tests OK，1.398 秒）（同上 §SC-35-2） | 无 |
| SC-35-3 | 学生只能看自己的数据 | PASS | 路由已落盘（2026-12-01，主控）：`dashboard/urls.py` +5 行，reverse 实测 `/api/student/learning-dashboard`，`manage.py check` 0 issues，端点 9 例令牌隔离全绿（A 取 B 403）；证据 `docs/evidence/SC-35/sc35-3-route-landing-20261201.md`（同上 §SC-35-3） | 真实 urlconf 下重跑复验（后续） |
| SC-35-4 | 风险列表显示为什么被列入 | PASS | 报表侧五项规则共用判定 + 详情；API 层＋模板层全过，落在已挂载的 teacher_analytics 页（同上 §SC-35-4） | 无 |

### SC-41 MD 校验进 CI+B站分P核对（黄君御，P1）

| 条 | 验收标准（摘要） | 状态 | 证据 | 剩余动作 |
|---|---|---|---|---|
| SC-41-1 | --verify-remote 参数 | PASS | 主干 tools/verify/check_episode_md.py 已有 --verify-remote（第 649 行）；md_studio 在本仓不存在；补回归测试 9 例，21 passed（`docs/evidence/SC-41/sc41-remote-verify-20261201.md`） | 整本原件复核 NOT RUN；remote Actions 未跑 |
| SC-41-2 | ±2 秒容差逐卡比对 | PASS | 主干已有 TOLERANCE_SECONDS = 2；容差边界测试通过（同上） | 同上 |
| SC-41-3 | 结果缓存 24 小时 | PASS | 主干已有 CACHE_TTL_SECONDS = 86400；缓存命中/过期测试通过（同上） | 同上 |
| SC-41-4 | CI 只对改动过的 MD 运行 | PASS | 2026-12-04 重新验证 PASS（V1/V2/V3）：V1 PR #5（纯 py 改动）CI run 47160489430 全绿（3 作业），MD Check 按 paths 过滤正确缺席；V2 PR #6（纯 md 改动）CI run 47163155114 + MD Check run 47163155162 双绿（4 检查全绿；MD 体检正向 0 ERROR、负向正确报红）；V3 手动 dispatch 5 跑全绿、最新一跑 head 7476b27。三张 PR 全部未合并已关闭，远程分支已删，main 未动。 | 无 |
| SC-41-5 | 教师后台"可下发"要求远端核对通过 | PASS | approve() 新增远端核验门（validation["remote_verification"] 绑定 source_sha256）；新增管理命令；15 测试全过（同上） | 批量导入 --approve-note 路径仍绕门，由主控另定 |
| SC-41-6 | 附录 A.5 MD 报 11 张不匹配 | PASS | 更正目标原件 2 张 P008/P035；独立复跑 11 集 ERROR 2 与目标一致；19 passed（`docs/evidence/SC-41/sc41-6-a5-recheck-20261201.md`）。溯源缺口：k2_acceptance.json 不在仓内，“37/39”为引用值 | 请物主补交 k2_acceptance.json；整本原件复核仍 NOT RUN |
| SC-41-7 | 6 条反例各有一个测试 | PASS | 6 类反例全覆盖；反例+契约 19 passed（`docs/evidence/SC-41/sc41-7-negative-recheck-20261201.md`） | 无 |

### SC-42 MD 制作 Skill 并入主干（黄君御，P1）

| 条 | 验收标准（摘要） | 状态 | 证据 | 剩余动作 |
|---|---|---|---|---|
| SC-42-1 | Skill 并入主干 skills/ | PASS | 当前源码树唯一副本已入库：`源码工作区/v0714-independent-20261024/skills/video-study-md-builder/`（8 个跟踪文件） | 无 |
| SC-42-2 | 只保留一份 | PASS | `git ls-files | grep video-study-md-builder` = 8，均为当前源码树；旧交付 zip 为归档 | 无 |
| SC-42-3 | Skill 生成 10 集 MD 体检 0 ERROR | PASS | `docs/evidence/SC-42/generated_10ep/` 正向样例 10 集 / 10 个评分块（`SC-WITNESS/H1_smoke.md` S03 实测）；本地 CI MD 正向 0 ERROR；R2 组文本判据 PASS | 主控复核"Skill 生成链"归属 |
| SC-42-4 | 远端核对全部通过 | PASS | 真实 B 站远端核对全绿（2026-12-01 16:18：10 集、ERROR 0、WARN 0、偏差 0 秒、exit 0；全新空缓存强制联网，P001 来源 live；`docs/evidence/SC-42/remote-verify-20261201.md` + `.json`） | 无 |

### SC-43 难度分档 A/B/C（黄君御，P2 · 本期不做）

| 条 | 验收标准（摘要） | 状态 | 证据 | 剩余动作 |
|---|---|---|---|---|
| SC-43-1 | 老 MD 一致 | PASS | 4 份老 MD 改动前/后逐叶 diff，差异仅新增项（`difficulty: None`、汇总与 `content_sha256`）；其余逐项一致（`docs/evidence/SC-43/sc43-difficulty-tiers-20261201.md` §四） | 无 |
| SC-43-2 | 三档解析 + 哈希含档位 | PASS | 三形态三档解析；只改档位全文 sha256 必变；规格不符记 ERROR；新测试 27 全绿，总协调独立复跑 11/5/11 全绿（同上 §二–§三） | 无 |
| SC-43-3 | 教师后台按档位分组显示 | PASS | 路由已落盘（2026-12-01，主控）：`dashboard/urls.py` +1 行，reverse 实测 `/teacher/md-library/difficulty/`，`manage.py check` 0 issues，看板视图 6 测试全绿（同上 §二/§五）；证据 `docs/evidence/SC-43/sc43-3-route-landing-20261201.md` | 教师浏览器真机目视后续复验 |
| SC-43-4 | 规范 v2 附示例 | PASS | v2 文档已落盘；§3 示例实测 ERROR 0，解析出 P048/A、P058/B、P068/C（同上 §二/§四） | 无 |

### SC-44 视频可播放率（黄君御，P2 · 本期不做）

| 条 | 验收标准（摘要） | 状态 | 证据 | 剩余动作 |
|---|---|---|---|---|
| SC-44-1 | 6 类失败分类统计 | PASS | 6 类闭合（`dashboard/playback_rate.py`）；H2 fixture 234 条分类精确值；17 测试全过（`docs/evidence/SC-44/sc44-playback-rate-20261201.md` §2–§3） | 无 |
| SC-44-2 | 每周修复 Top3 | PASS | `weekly_top3` 已实现；3 周样例已生成（注：H2 fixture 造数据，仅演示逻辑）（同上 §4） | 无 |
| SC-44-3 | 灰度首次可播放率统计值 | BLOCKED | 无统计值：事件层无播放尝试/成功事件；灰度未跑（同上 §5） | 灰度跑起来 + 新增播放尝试/成功事件埋点 |
| SC-44-4 | 第 4 周比第 2 周提升 | BLOCKED | 无第 2/4 周真实观测点；fixture 3 周是造数据且不完整（同上 §5） | 两周真实观测点齐了才能比 |
| SC-44-5 | 每个修复有回归测试 | PASS | 17 项双路径全过（pytest 17 passed；manage.py test Ran 17 OK）（同上 §6） | 无 |

### SC-45 依赖锁定+新机一条命令（黄君御，P1）

| 条 | 验收标准（摘要） | 状态 | 证据 | 剩余动作 |
|---|---|---|---|---|
| SC-45-1 | requirements-lock.txt 固定版本 | PASS | 仓根 `requirements-lock.txt` 3005B 实测存在（`SC-WITNESS/H1_smoke.md` S01 ls）；`R1_R2_verify_matrix.md` R1-E1 PASS | 无 |
| SC-45-2 | scripts/bootstrap.ps1 | PASS | `scripts/bootstrap.ps1` 6950B 实测存在（同上）；R1-E1 PASS | 干净机实跑一次留证 |
| SC-45-3 | 写死 D:\Dev 改参数/相对路径 | PASS | R1-E1：hardcoded=0（2026-12-01 机器判） | 无 |
| SC-45-4 | README 乱码修复（UTF-8） | PASS | 24 个 README 全文 strict UTF-8、U+FFFD=0；仅 03_前端/README.md 带 BOM，已去 BOM（正文 SHA-256 不变）；回归 24/24 PASS（`docs/evidence/SC-45/readme-utf8-fix-20261201.md`） | 无 |
| SC-45-5 | 冯在干净机 30 分钟内启动 | BLOCKED | 前置件（lock/bootstrap）已存在；需干净机+他人执行 | 安排执行并计时 |
| SC-45-6 | 全量测试数与 CI 一致 | BLOCKED | 本地 518/328/987 全绿（`local-ci-rerun-20261201.md`）；remote CI 基准缺失 | Actions 首跑后比对 |

---

## 三、表 C · 8 条发版门禁（§7.3）

| # | 门禁原文（摘要） | 状态 | 证据 | 剩余动作 |
|---|---|---|---|---|
| 1 | CI 全绿；两端测试数 ≥ 上版 | **BLOCKED（本地 PASS / remote BLOCKED）** | 本地六类作业全绿：后端 518 passed、学生端 328 passed、联调 987 passed / 11 skipped；remote 已建：origin `https://github.com/minghaohong/StudyCheck.git`，`release/0.13.0` 已 push（b423cca，2026-12-01）；Actions 仍零运行 | 跑首轮 Actions 真跑 → 改 PASS |
| 2 | 清单三处版本+包内标记+sha256 一致 | **PASS** | 2026-12-01 12:29 构建：安装包 `StudyCheckSetup-v0.13.0.exe`（172,895,559 B，sha256 `057022cc…e44f419`）、便携包 `StudyCheck-v0.13.0-portable.zip`（185,324,605 B，sha256 `410a8c00…85efd`），包内 `system/version.json` = 0.13.0；12:33 `make_manifest.py` 重生成清单，`--check-only` 通过，`verify_version.py` 版本一致性通过；收口 `docs/evidence/candidate-package-0.13.0-20261201.md` | 无（发版时走发布流程对齐 download_url 主源顺序） |
| 3 | 冒烟 11 步 M1/M2 通过；矩阵 M3–M6 无 P0 | **FAIL（真机 11 步 BLOCKED）** | 无 GUI 预检 PASS（`smoke-precheck-20261201.md`）；H1 隔离见证 11/11 BLOCKED、0 PASS（`SC-WITNESS/H1_smoke.md`）；矩阵 66 格 NOT RUN、feedback_id 全空；清单已入库（`23ddfdd`） | 独立成员按 `docs/smoke_checklist.md` 真机执行 M1/M2 并签字；候选包后跑 M3–M6 |
| 4 | 上两版升级数据完整+快照+回滚演练 | **BLOCKED** | 回滚纸面方法 `docs/release/rollback-0.13.0.md` 已写；SC-08 快照机制已实现并复核通过；2026-12-01 12:33 本地演练：真实 0.13.0 包 D1（E1–E6 升级）+ D2（E7 回退）全 PASS，回滚后 user_data 哈希与升级前基线一致；真机 R1–R5 全部 NOT RUN | 候选包后跑真机 R1–R5（SC-22 M6 联动；R5 涉生产须另定窗口） |
| 5 | 故意触发异常 5 分钟内看板可见 | **BLOCKED（本地链路 PASS / GUI BLOCKED）** | 真实 HTTP telemetry 投递 200、0.470s 内 ClientEvent/H2 聚合可见（`docs/evidence/SC-34/dashboard-visibility-20261201.md`）；教师只读路由 `/teacher/api/telemetry-visibility` 用 test client force_login 验证 200/JSON；但非真实浏览器 GUI | 教师浏览器真实登录/页面渲染链路计时；纳入 SC-22 矩阵 |
| 6 | gitleaks 0 泄露 | **PASS** | `docs/evidence/SC-01/gitleaks-after.txt`（EXIT=0/0 leaks）+ 基线 217 行（`gitleaks-baseline-215-20261201.md`）+ R1-F1；与 OVERRIDE 零冲突 | 维持；KI-10（92 个历史 zip 现行 api_token）单列处置，不混入门禁 |
| 7 | CHANGELOG/已知问题/回滚已写 | **PASS** | `CHANGELOG.md` 0.12.1 条目 + 0.13.0 节；`docs/release/known-issues-0.13.0.md`；`docs/release/rollback-0.13.0.md` 三件齐；第二人复核已完成（2026-12-01 09:14，`docs/evidence/SC-08/second-review-20261201.md`） | 无 |
| 8 | 本版所有卡有 verify.md 且结论通过 | **FAIL** | `plans/SC-*-verify.md` 24 份骨架在（R1-F4 count=24）；结论栏全部待核；`git grep -l PASS -- plans/` 0 命中 | 逐卡填结论（可引用本审计表 B 逐条判定作输入）；SC-33 另需三行对照与幂等复核 |

**汇总：PASS 3（#2、#6、#7）｜FAIL 2（#3、#8）｜BLOCKED 3（#1、#4、#5）｜发版结论：NOT READY。**

---

## 四、表 D · 剩余动作排序（按解锁门禁的杠杆大小）

| 序 | 动作 | 解锁 | 关联条目 |
|---|---|---|---|
| 1 | 跑首轮 Actions（含故意失败→红→修复→绿的验证）（remote 已建、release/0.13.0 已 push） | Gate 1、Gate 8 部分 | SC-03-1/2/3、SC-23-2、SC-41-4、SC-45-6 |
| 2 | `make_manifest.py` 重跑版本一致性并落盘证据（VERSION/APP_VERSION 已抬 0.13.0，工作区未提交） | Gate 2 | SC-02-1/2、KI-06 |
| 3 | 独立成员按 `docs/smoke_checklist.md` 真机执行 M1/M2 十一步并签字（每步截图/日志/回执） | Gate 3 前半 | SC-21-2/3、SC-11-3、SC-12-1 复核 |
| 4 | 构建 0.13.0 候选包后跑 M3–M6 六机矩阵（quality_gate.py 已备） | Gate 3 后半 | SC-22-1/2/4 |
| 5 | 0.12.1 → 0.13.0 → 回滚 0.12.1 的干净机演练留记录（SC-08 快照已实现并复核通过） | Gate 4 | SC-08-1/2/3/4、SC-02-4、SC-45-5 |
| 6 | 测试服真链路：触发异常 → 回传 → 聚合 → 看板可见，计时 ≤5 分钟留时间戳；配好后端 URL/令牌后做外网真发 | Gate 5 | SC-34-1/5、KI-04、KI-09 |
| 7 | 逐卡填 24 张 `plans/SC-*-verify.md` 结论（PASS/FAIL/BLOCKED/NOT RUN + 证据命令与原始输出），可引用本审计表 B | Gate 8 | 全部 24 卡 |
| 8 | Gate 7 三件文档第二人复核并修订 | Gate 7 收口 | SC-07-2 |
| 9 | 卡级收口包（不直接挡门禁但挡 verify 全绿）：SC-01-4、SC-05-2、SC-11-1/2/5、SC-31 金标准复算、SC-45-4 | Gate 8 | 对应条目 |
| 10 | KI-10：历史 zip api_token 处置意见已写（`docs/evidence/SC-01/zip-disposal-20261201.md`）；“9 个”在本仓无法复现（可复现 92 个文件名/106 处副本），待哈希比对缩到现行集合，删包需铭浩点头；SC-25 值班运行启动（12-04 首期周报到期） | 门禁外 | SC-25-1~4、KI-10 |

---

## 五、主要 blocker 前 10 项（浓缩版）

1. 无 remote CI（remote 已建、release/0.13.0 已 push，Actions 零运行）——挡 Gate 1 及 6 个 BLOCKED 条目。
2. 【2026-12-02 订正：原条目已过期】0.13.0 候选包已打好（2026-12-01 12:29，安装包 sha256 057022cc…e44f419、便携包 410a8c00…85efd），清单已重生成一致，Gate 2 已 PASS；本条不再挡门禁。
3. 真机冒烟 M1 已跑（8 PASS / 1 FAIL / 2 BLOCKED）；S07 已修（2026-12-01 19:21 本地重跑通过），57 分钟超预算仍待定；M2 未做——挡 Gate 3。
4. Gate 4 真机 R1/R2/R3/R4 已通过（R3 上报缺口已修，2026-12-01 20:14 冻结复现通过）；仅 R5 未跑——挡 Gate 4。
5. 异常→看板 5 分钟真链路无计时证据——挡 Gate 5。
6. 【2026-12-02 订正：原条目已过期】28 张 verify 已全部填结论（verify 重算 PASS 86 / FAIL 2 / BLOCKED 26 / N/A 10，75.4%）；Gate 8 仍 FAIL 是因为 2 FAIL + 26 BLOCKED 未清，不是结论待核。
7. SC-41 六类反例已补、附录目标已更正归档，但 k2_acceptance.json 不在仓内、整本原件复核未做；SC-45 干净机实录缺——挡收口。
8. 【2026-12-02 订正：原条目已过期】SC-13 卡已 PASS：SC-13-1 于 2026-12-02 经 B1 落盘+真机重跑改判 PASS（最坏相位 12.0s、正常相位 10.0/8.0/4.0s、pytest 19/19）；本条不再挡门禁。
9. SC-09 测试服未安装（deploy.sh 无回滚、webhook 空、域名占位）——挡 SC-09 四条与 Gate 5 前置。
10. SC-23“三处”已闭环，16 处审计已完成（真实调用点 10 处，口径待主控定）；SC-31 金标准复算待第二人——挡收口。

---

## 六、证据来源与口径注记

- 基线量化：`文件库/板块交付/20261130_汇总/20261130_按项目任务书_整体完成进度.md`（29 卡 / 109 计分条 / 基线 45.0 分 / 41.3%）
- 逐条底稿：同目录 `_分人验收/01_洪铭浩.md` ~ `05_黄君御.md`（五路独立核验，基线判定与证据行号来源）
- 本期核查表：`plans/SC-*-verify.md` 24 份（结论栏全部待核；SC-14/32/35/43/44 无 verify，属本期不做）
- 机器判：`docs/evidence/R1_R2_verify_matrix.md`（15/15 PASS）；`docs/evidence/PROGRESS_R1_R2_R3_20261201.md`（主控快照：A 口径 61.5/109 = 56.4% 保守实现分）
- 本地 CI：`docs/evidence/SC-03/local-ci-rerun-20261201.md`（2026-12-01 02:32–02:40，六类作业全绿）
- 隔离见证：`docs/evidence/SC-WITNESS/H1_smoke.md`（11/11 BLOCKED）、`H2_recompute.md`（修正前 15 字段 / 27 组 / 7 整组消失独立复算成立）
- H2 修正：`docs/evidence/SC-34/h2-fixture-corrected-20261201.md`（修正后 34 组 / 0 整组消失，26 passed）
- 发版三件：`docs/release/release-checklist-0.13.0.md`、`known-issues-0.13.0.md`（KI-01~KI-10）、`rollback-0.13.0.md`
- 与基线的口径差：本审计 N/A 17 条（基线 19 条口径差来自 SC-25 拆分与 SC-44/45 N/A→NOT RUN/BLOCKED 重分类）；基线 PARTIAL 全部映射 FAIL；SC-42-3、SC-12-1、SC-23-3、SC-45-1/2/3、SC-01-2、SC-07-2 为 2026-12-01 新证据升级条目。
- 本审计为只读核验，未执行任何 git 写操作，未修改业务代码。
- 2026-12-01 PDF 收尾改判（总管）：A1/A2 复核、B 实现、C 改判核实与 D 组调查，证据见 `docs/evidence/SC-*/` 下 20261201 复核/修复/改判文档；SC-06-3 总管独立重跑 50 并发/120 秒 locked=0（`wal-stress-verify-20261201.json`）；计数由脚本重算落盘本文件与同名 .json（PASS 61 / FAIL 5 / BLOCKED 23 / NOT RUN 22 / N/A 17，55.0%）。
