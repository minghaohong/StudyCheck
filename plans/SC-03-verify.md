# SC-03 建立 CI（持续集成） · 核查表

> 负责人：洪铭浩｜优先级：P0｜复核人：verify-conclusions agent｜创建：2026-12-01｜结论核定：2026-12-01

| # | 验收标准（任务书原文） | 操作 | 证据 | 结论 | 复核人 | 日期 |
|---|---|---|---|---|---|---|
| 1 | 提交一个故意失败的测试，PR 显示红色且无法合并（附截图）。 | `gh pr checks <PR号>` + PR 页截图 | 2026-12-04 重新验证 PASS（E1–E3）：PR #7 故意失败测试（test_sc03_1_intentional_failure.py，assert False 探针），CI run 47167707993：恰好 1 个 run、学生端+联调作业 fail（唯一失败就是探针本身，1 failed/413 passed）、后端测试与版本一致性 pass，mergeable_state blocked——故意失败正确变红、无法合并；PR 未合并已关闭、远程分支已删、main 未动。PR 触发不跑的原因已定位：GitHub 2026-12-02 数据库事故丢触发（16:50–16:55 Actions 降级，19:52 恢复；三张旧 PR #1/#2/#3 全在降级窗口内），仓库配置无问题；探针 PR #4 建后 5 秒双 workflow 同时触发（CI 47157702326、MD Check 47157702327）。E4（第二审批人维度）未验证，按用户决定不再要求。 | PASS | 总协调 | 2026-12-04 |
| 2 | 恢复后 CI 绿，日志中能看到学生端和后端的测试通过数。 | Actions 运行日志，找 `passed` / `Ran N tests` | 合流后 main HEAD a2ff9d63 两轮 4 绿：合流 push run 46927995301（CI 6 分 58 秒，3 作业全 success）+ MD Check run 46927995393（19 秒，success）；稳定性重跑 run 46934193624（CI 3 作业全 success；后端 Ran 608 tests、学生端 413 passed、联调 972 passed / 54 skipped / 0 failed，C3 通过，日志无 repair/scan）+ MD Check run 46934195640（success）。证据 `docs/evidence/SC-03/merge-verify-20261203.md` | PASS | 总协调 | 2026-12-03 |
| 3 | CI 单次运行不超过 20 分钟。 | Actions 运行时长（started/completed） | 首跑 run 46808910637 全程 8 分 25 秒（04:18:29Z→约 04:26:54Z）；最长作业后端 421 秒 ≈ 7 分钟；四作业均在 20 分钟 timeout 内 | PASS | 总协调 | 2026-12-02 |
| 4 | README 增加 CI 徽章和"如何本地复现 CI"说明。 | `grep -n -i "badge\\|actions\\|workflow" README.md` | 徽章占位 `{{CI_BADGE_ORG}}/{{CI_BADGE_REPO}}`（配置 remote 后替换，README.md:3-4）；「本地复现 CI」章节已增（README.md:93 起，四作业逐条对照本地命令/工作目录/环境变量来源/预计耗时）；已写明“Gate 1 最终判定以 remote Actions 为准，本地全绿 ≠ remote Actions”（README.md:98）；证据 `docs/evidence/SC-03/readme-ci-20261201.md`，引用 `docs/evidence/SC-03/local-ci-rerun-20261201.md` | PASS | verify-conclusions agent | 2026-12-01 |

## 备注

- 本卡当前通过率：100%（PASS 4 / BLOCKED 0，计分 4）
- 验收原文出处：`sc_split/01_洪铭浩.md:49-52`（2026-11-21 项目任务书 第六部分）
- 2026-12-01 核定小结：BLOCKED 3（#1~#3，全部卡在"仓库无 remote、Actions 零运行"）/ PASS 1（#4，README 徽章占位 + 本地复现 CI 章节已补齐，证据见 `docs/evidence/SC-03/readme-ci-20261201.md`）。本地 CI 复跑六类全绿是本卡最硬的实现线证据，但按规则不得据此判 #1~#3 PASS。
- 2026-12-02 改判小结（Actions 首跑 run 46808910637，3 红 1 绿，8 分 25 秒）：#2 BLOCKED→FAIL（CI 不绿）、#3 BLOCKED→PASS（8 分 25 秒）、#1 维持 BLOCKED（无故意失败 PR，从未检验）；本卡 PASS 2 / FAIL 1 / BLOCKED 1，通过率 50.0%。三处修复已落盘，见 `docs/evidence/SC-03/actions-3red-fix-20261202.md`，重跑翻绿后 #2 再议。
- 2026-12-03 改判小结（合流后 main 两轮 CI 4 绿）：#2 FAIL→PASS（run 46927995301/46927995393、46934193624/46934195640；后端 608、学生端 413、联调 972 passed / 54 skipped / 0 failed，C3 通过）；#1 维持 BLOCKED（3 个验证 PR #1/#2/#3 + 1 次空提交重推均未触发任何 pull_request 运行，PR 触发原因待查）；本卡 PASS 3 / BLOCKED 1，通过率 75.0%。证据 `docs/evidence/SC-03/merge-verify-20261203.md`。
- 2026-12-04 改判小结（PR 触发原因已定位 + 重新验证）：#1 BLOCKED→PASS（PR #7 故意失败测试红 + 无法合并，CI run 47167707993，唯一失败为探针本身 1 failed/413 passed；PR 触发不跑系 GitHub 2026-12-02 数据库事故丢触发，仓库配置无问题；E4 第二审批人维度未验证，按用户决定不再要求）；本卡 PASS 4 / BLOCKED 0，通过率 100%。
