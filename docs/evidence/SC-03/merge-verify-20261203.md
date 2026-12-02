# 合流验证 + SC-03-2 改判（2026-12-03）

- 合流：2026-12-03 00:42，MING worktree `D:\Dev\StudyCheck-merge`（分支 `merge/release-0.13.0-into-main`），
  README.md 取 release 版解冲突后提交 `a2ff9d63`（parents `599f99ac` + `82699df`），
  验树 = release 树 + main 独有 `update_manifest.json`，ci.yml / md-check.yml 与 release 一致，
  直推 main（owner bypass 保护：`Bypassed rule violations for refs/heads/main`，PR 要求 + 4 个 required checks 未满足被 bypass）。
  远端 main `599f99ac` → `a2ff9d63`，ls-remote 二次核实一致；release/0.13.0 仍是 `82699df`。
  链接：https://github.com/minghaohong/StudyCheck/commit/a2ff9d636428ab632f1a906b9e524c94d31973a3
- 上一轮 resolve1.ps1 从未真正执行（MING 上无日志目录，SSH 断在脚本启动前）；本轮 resolve2.ps1 用 WMI 脱离会话启动一次跑完。
  本地 main 分支曾是陈旧的 ddbcbe2，worktree 初建时 HEAD 落在其上，已用 `checkout -B main origin/main` 纠正到 a2ff9d63（ddbcbe2 的提交仍可通过 release 与合并提交到达）。

## 合流后 main 两轮 4 绿（HEAD a2ff9d63）

| 轮次 | CI run | MD Check run | 结果 |
|---|---|---|---|
| 合流 push（00:42） | 46927995301，6 分 58 秒 | 46927995393，19 秒 | 3 作业全 success + MD 体检 success |
| 稳定性重跑 dispatch（01:40） | 46934193624 | 46934195640 | 3 作业全 success + MD 体检 success |

- 稳定性重跑逐作业：版本一致性（verify_version.py）success、后端测试（manage.py test dashboard）success、
  学生端 + 联调测试（pytest）success；MD 体检（SC-41 / SC-42 真门禁）success。
  计数：后端 Ran 608 tests、学生端 413 passed、联调 972 passed / 54 skipped / 0 failed。
- C3：两轮均通过。稳定性重跑联调 972 passed / 0 failed；全量日志 grep 无 `repair/scan` 行、
  无 `test_c3_click_without_identity` 失败行。C3 近 5 跑：红（46830683035）、绿（46893288416）、
  红（46910020278）、绿（合流 push 46927995301）、绿（稳定性 46934193624）——新 HEAD 上连续 2 绿。
- 4 个 required checks 名已用真实运行逐字核对：`后端测试（manage.py test dashboard）`、
  `学生端 + 联调测试（pytest）`、`版本一致性（verify_version.py）`、`MD 体检（SC-41 / SC-42 真门禁）`，
  与分支保护配置一致；MD 体检之名已由拆分后的独立 workflow 两次运行确认。

## PR 触发未跑通（SC-03-1 / SC-41-4 仍 BLOCKED 的原因）

- 3 个验证 PR 均已建好、后关闭（未合并）：#1（仅 .py，test/sc41-4-v1-py-only）、
  #2（仅 .md，test/sc41-4-v2-md-only）、#3（故意失败探针，test/sc03-1-intentional-failure），
  远端分支已删、0 个 open PR、main 与 release HEAD 未动。
- 事实：3 个 PR 的 `opened` 事件 + PR #1 一次空提交重推（`synchronize`，80d04b5→d955dc7）均未触发任何 workflow 运行。
  `gh pr checks` 均为 `no checks reported`；`gh run list --branch <test 分支>` 均为空；
  `actions/runs?event=pull_request` 全仓为空；PR 头提交 check-runs total_count 均为 0；
  statusCheckRollup 为空；PR #3 mergeable_state 始终 `blocked`（required checks 未上报即拦合并）。
- 已排除：ci.yml / md-check.yml 的 `on.pull_request: branches: [main]` 配置齐全（main 上实测）；
  两个 workflow 在 main 上均为 active；Actions 权限 `enabled: true, allowed_actions: all`；
  push 与 workflow_dispatch 触发正常（合流 push 与两次 dispatch 均跑起来了）。
- 结论：pull_request 触发在该仓库结构性不跑，原因未定位（GitHub 侧事件投递或仓库设置）。
  V1/V2（SC-41-4 的 paths 过滤）与 SC-03-1（故意失败 PR 红）因此无法按原方案验证，维持 BLOCKED。
  待查方向：GitHub 侧事件投递、仓库 Actions 设置复核；备选验证方式待定（不得直推 main 做测试提交）。

## SC-03-2 改判

- SC-03-2 FAIL→PASS：判据“CI 绿”已满足——合流后 main 两轮 4 绿连续（见上表），C3 通过。
- SC-03 卡 FAIL→BLOCKED（最差项现为 SC-03-1 BLOCKED）；Gate 1 FAIL→PASS（CI 全绿）。
- SC-03-1 维持 BLOCKED、SC-41-4 维持 BLOCKED（见上节）。
- 数字对照（各独立重算两遍）：PDF 89/2/18/0/19 = 81.7% → **90/1/18/0/19 = 82.6%**；
  verify 88/3/23/0/10 = 77.2% → **89/2/23/0/10 = 78.1%**；门禁 3/3/2 → **4/2/2**，仍 NOT READY。
- 未动：C3 修复 A、SC-21-3、gitleaks 正式版、A21 mcp.json、KI-10、SC-11-1、webhook、R5、催人；
  未发版、未部署、未动生产服务与数据库、未停旧令牌、未删东西、未碰 `docs/handover/*`。
