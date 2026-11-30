# SC-41 MD 校验进入 CI，并加入 B站分P核对 · 核查表

> 负责人：黄君御｜优先级：P1｜复核人：verify-conclusions agent｜创建：2026-12-01｜结论核定：2026-12-01

| # | 验收标准（任务书原文） | 操作 | 证据 | 结论 | 复核人 | 日期 |
|---|---|---|---|---|---|---|
| 1 | 用附录 A.5 中"39 集指向 31P"的那份 MD，工具应报告 11 张卡不匹配 | `python check_episode_md.py --verify-remote <该 MD>` | 检出能力证：synthetic_bad 11 张 exit 1；原件实测更正为 2 张错配（P008/P035），负向样例报红 EXIT=1（`docs/evidence/SC-03/local-ci-rerun-20261201.md` 05c）；`--verify-remote` 已入源码树，但附录 A.5 原件未入库 | FAIL | WorkBuddy 主控 | 2026-12-01 |
| 2 | 6 条反例之「缺时长」各有一个测试 | `pytest -k missing_duration` | `04_测试与联调/tests/test_check_episode_md_negative_cases.py` 已补 12 例；`test_missing_duration_*` 通过（31a4516） | PASS | WorkBuddy 主控 | 2026-12-01 |
| 3 | 6 条反例之「写"约 20 分钟"」各有一个测试 | `pytest -k approx_duration` | `test_approx_duration_*` 通过（31a4516） | PASS | WorkBuddy 主控 | 2026-12-01 |
| 4 | 6 条反例之「半角分隔」各有一个测试 | `pytest -k halfwidth` | `test_halfwidth_separator_*` 通过（31a4516） | PASS | WorkBuddy 主控 | 2026-12-01 |
| 5 | 6 条反例之「章节题面」各有一个测试 | `pytest -k chapter_title` | `test_chapter_title_*` 通过（31a4516） | PASS | WorkBuddy 主控 | 2026-12-01 |
| 6 | 6 条反例之「规格块未同步」各有一个测试 | `pytest -k spec_sync` | `test_spec_sync_mismatch_*` 通过（31a4516） | PASS | WorkBuddy 主控 | 2026-12-01 |
| 7 | 6 条反例之「混合形态」各有一个测试 | `pytest -k mixed` | `test_mixed_form_*` 通过（31a4516） | PASS | WorkBuddy 主控 | 2026-12-01 |

## 备注

- 本卡当前通过率：6/7；#1 因附录 A.5 原件未入库仍 FAIL。
- 验收原文出处：`sc_split/05_黄君御.md:7-8`（2026-11-21 项目任务书 第六部分）
- 拆分说明：原文「6 条反例（…）各有一个测试」逐条反例拆行。口径提示：§9.5 记第 6 条为 PARTIAL，原件实测仅 2 张错配（P008/P035），验收目标需更正。
- 2026-12-01 修订：`--verify-remote` / ±2s / 24h 缓存已在当前源码树；6 类反例测试已补并通过（31a4516）。#1 仍缺附录 A.5 原件/更正目标归档。
- 已证部分：本地 CI md-check 正向 0 ERROR（05a 严格体检 / 05b 远端 fixture 核对均 exit 0）、负向预期报红（05c exit 1）——`docs/evidence/SC-03/local-ci-rerun-20261201.md`；remote Actions BLOCKED；教师后台“可下发”缺远端核验门。
- 剩余动作：归档更正后的 A.5 验收目标；跑 remote Actions。
