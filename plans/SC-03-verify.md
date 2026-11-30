# SC-03 建立 CI（持续集成） · 核查表

> 负责人：洪铭浩｜优先级：P0｜复核人：verify-conclusions agent｜创建：2026-12-01｜结论核定：2026-12-01

| # | 验收标准（任务书原文） | 操作 | 证据 | 结论 | 复核人 | 日期 |
|---|---|---|---|---|---|---|
| 1 | 提交一个故意失败的测试，PR 显示红色且无法合并（附截图）。 | `gh pr checks <PR号>` + PR 页截图 | `git remote -v` 为空、GitHub Actions 零运行；本地六类作业全绿（`docs/evidence/SC-03/local-ci-rerun-20261201.md`）但无 PR/Actions 可见性证据 | BLOCKED | verify-conclusions agent | 2026-12-01 |
| 2 | 恢复后 CI 绿，日志中能看到学生端和后端的测试通过数。 | Actions 运行日志，找 `passed` / `Ran N tests` | 本地：后端 518 passed / 学生端 328 passed / 联调 987 passed、11 skipped（`docs/evidence/SC-03/local-ci-rerun-20261201.md`，原始日志 `tmp/local-ci-rerun-20261201/`）；remote Actions 未跑 | BLOCKED | verify-conclusions agent | 2026-12-01 |
| 3 | CI 单次运行不超过 20 分钟。 | Actions 运行时长（started/completed） | `ci.yml` 四作业 timeout 20min；本地合计约 9 分钟（158.9s+10.1s+257.0s 等，同上证据）；未在 Actions 真跑计时 | BLOCKED | verify-conclusions agent | 2026-12-01 |
| 4 | README 增加 CI 徽章和"如何本地复现 CI"说明。 | `grep -n -i "badge\\|actions\\|workflow" README.md` | 徽章为占位 `<ORG>/<REPO>`；无"本地复现 CI"章节（`_分人验收/01_洪铭浩.md` SC-03#4） | FAIL | verify-conclusions agent | 2026-12-01 |

## 备注

- 本卡当前通过率：25.0%（进度报告 §二 总表）
- 验收原文出处：`sc_split/01_洪铭浩.md:49-52`（2026-11-21 项目任务书 第六部分）
- 2026-12-01 核定小结：BLOCKED 3（#1~#3，全部卡在"仓库无 remote、Actions 零运行"）/ FAIL 1（#4）。本地 CI 复跑六类全绿是本卡最硬的实现线证据，但按规则不得据此判 PASS。
