# SC-43 难度分档 A/B/C · 核查表

> 负责人：黄君御（任务书）｜实施：SC-43 worker｜优先级：P2｜复核人：待主控复核｜创建：2026-12-01｜结论核定：2026-12-01

| # | 验收标准（任务书原文） | 操作 | 证据 | 结论 | 复核人 | 日期 |
|---|---|---|---|---|---|---|
| 1 | 老 MD 导入结果与改动前一致（难度分档引入后，旧 MD 导入行为不变） | 改动前/后同一脚本跑 4 份老 MD（逐集 2 集、逐集+评分块、逐集+规格块、课程册 6 卡），逐叶 diff 解析/体检/后端校验输出 | `docs/evidence/SC-43/baseline_before.json`、`baseline_after.json`、`baseline_backend_before.json`、`baseline_backend_after.json`：差异仅新增项——每卡 `difficulty: None`、新增 `difficulties` 汇总与 `content_sha256`；errors/warnings/退出码/ok/problems/cards/videos/format/时长/题面/规格对账全部逐项一致；另 `tests/test_difficulty_tiers.py::test_old_md_all_ungraded`、`test_old_spec_has_no_difficulty_key` 通过 | PASS | SC-43 worker | 2026-12-01 |
| 2 | 三档 MD 正确解析且哈希含档位（A/B/C 三档解析正确，内容哈希把档位算进去） | 三档 MD（逐集裸行/卡片/课程册三形态）跑解析 + 规格对账 + 体检 + 后端校验；只改档位对照哈希 | 前端 `03_前端/tests/test_difficulty_tiers.py` 11 passed；体检 `04_测试与联调/tests/test_check_episode_md_difficulty.py` 5 passed；后端 `dashboard.tests_md_library.DifficultyTierTests` 5 passed；只改档位行全文 sha256 必变（`test_upload_stores_difficulties_and_sha_changes_with_tier`）；`content_hash` 三档互异且与顺序无关；规格档位不符记 ERROR（`test_spec_difficulty_mismatch_is_error`）；非法档位只 WARN | PASS | SC-43 worker | 2026-12-01 |
| 3 | 教师后台按档位分组显示（教师端按 A/B/C 分组看） | 新视图模块 `dashboard/difficulty_views.py` + 模板 `teacher_md_difficulty.html`：主档位分组（并列 A > B > C，全 0 归未分档），RequestFactory 调视图断言 200 与分组 HTML | 后端 `dashboard.tests_difficulty_views` 6 passed（含 `test_board_renders_groups`：200、含“A 档”、两条目标题、“共 2 份资料”、空组保留展示）；`test_falls_back_to_source_markdown_for_old_items` 覆盖老条目无汇总时的现算回退。路由已落盘（2026-12-01，主控）：`dashboard/urls.py` +1 行，reverse 实测 `/teacher/md-library/difficulty/`，`manage.py check` 0 issues。残留：教师浏览器真机目视待补，后续复验。证据 `docs/evidence/SC-43/sc43-3-route-landing-20261201.md` | PASS | SC-43 worker | 2026-12-01 |
| 4 | 格式规范更新到 v2 附示例（MD 格式规范文档升 v2，带三档示例） | 新建 `05_文档/逐集作业MD格式规范_v2_20261201.md`（v1 文件不动）：§2.3 档位行、§2.5 规格 `difficulty` 字段、§3 三档完整正例（真实 EVAL + 规格块）；skill 契约同步一节 | v2 文档已落盘；§3 示例实测：`check_episode_md.py` ERROR 0（WARN 1 为集号跳号，与 v1 示例同口径），解析出 P048/A、P058/B、P068/C，`difficulties` A1/B1/C1；`skills/video-study-md-builder/references/md-contract.md` 已补档位一节 | PASS | SC-43 worker | 2026-12-01 |

## 备注

- 口径来源：2026-11-21 任务书第六部分 SC-43 在分工总表（`00_分工总表_20261125.md:40`）
  只有一行“SC-43 难度分档（A/B/C）｜黄君御｜P2｜未开始｜`md_spec.py`／`md_parser.py`”，
  无逐条验收原文；本表 4 条口径取自 `docs/evidence/PDF_COVERAGE_20261201.md` 表 B
  SC-43 摘要（老 MD 一致 / 三档解析 / 后台分组 / 规范 v2）与本次任务书，未自造条目。
  任务书另注 SC-43“本期不做”（`05_黄君御_任务书_v2_20261125.md:33`），本次实施为
  2026-12-01 父任务直接指派，与“本期不做”冲突处以父任务为准，请主控裁定范围口径。
- 本卡当前通过率：4/4（待主控复核）。
- 验收原文出处：`docs/evidence/PDF_COVERAGE_20261201.md:312-316`（SC-43 节）。
- 2026-12-01 核定小结：PASS 4（#1、#2、#3、#4）；路由已落盘（2026-12-01，主控）：裁决 `plans/REQ-SC43-routes.md` 已闭合，reverse 实测 `/teacher/md-library/difficulty/`；剩余动作：教师浏览器真机目视（后续复验）；PDF 口径 SC-43-3 已于 2026-12-01 随路由落盘改判 PASS（证据 `docs/evidence/SC-43/sc43-3-route-landing-20261201.md`）。
- 已知口径差异（不拦 PASS，见证据文档 §5）：后端 `difficulties` 按行计数、
  `ungraded = 卡数 − 已分档数`，以后端自身卡识别（`CARD_RE` 只认 `HH:MM:SS`）为准；
  前端按卡计数、认 `MM:SS`；合规入库 MD 两者一致。
