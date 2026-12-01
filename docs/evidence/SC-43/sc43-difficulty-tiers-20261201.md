# SC-43 难度分档 A/B/C · 实现与验证证据（2026-12-01）

> 实施：SC-43 worker｜分支：`release/0.13.0`，HEAD `b423cca`｜工作根：
> `源码工作区/v0714-independent-20261024`｜Python：`D:\Dev\StudyCheck\.venv-studycheck\Scripts\python.exe`（3.14.10，pytest 9.2.0）
> 口径来源：2026-11-21 任务书第六部分 SC-43 在分工总表只有一行
> （`00_分工总表_20261125.md:40`：SC-43 难度分档 A/B/C｜黄君御｜P2｜未开始｜
> `md_spec.py`／`md_parser.py`），无逐条验收原文；本任务 4 条口径取自
> `docs/evidence/PDF_COVERAGE_20261201.md` 表 B SC-43 摘要与本次任务书。
> 注意：任务书另注 SC-43“本期不做”（`05_黄君御_任务书_v2_20261125.md:33`），
> 本次实施为 2026-12-01 父任务直接指派，与“本期不做”冲突处以父任务为准，
> 请主控裁定范围口径。

## 一、摸底结论（动手前）

- 前端难度选择器（SC-24-5，2026-12-01 12:01 已实现）只在学生端：
  `03_前端/web_ui_probe/app.js:3335-3427`，`DIFFICULTY_LEVELS` 为
  A 档“基础巩固”/ B 档“进阶提升”/ C 档“挑战冲刺”，写容器 `data-difficulty` +
  `localStorage['studycheck.difficultyLevel']`，非法档位拒绝；测试
  `03_前端/tests/test_difficulty_selector.py`。**解析层此前无档位概念**：
  `learning/md_parser.py`、`learning/md_spec.py`、`dashboard/md_library.py`、
  `tools/verify/check_episode_md.py` 全文无 `difficulty`（已 grep 核实）。
- 档位含义与前端选择器同一套；但层不同：前端存“学生当前选的档位”，
  本任务解析的是“MD 里每集标的档位”。

## 二、实现位置

档位行形态：卡内一行 `- 难度：B`（全角/半角冒号、大小写、尾部“档/级”都认；
值非法如 `D` 时忽略、按未分档处理）。归一口径 `normalize_difficulty` 在三处
同口径实现（后端不 import 前端解析器，与 `ARCHIVE_*` 正则的复制口径一致，
改动须同步；`md_spec` 不 import `md_parser` 以避循环）。

| 文件 | 改动 |
|---|---|
| `03_前端/learning/md_parser.py` | 新增 `DIFFICULTY_LEVELS` / `DIFFICULTY_LINE_RE` / `normalize_difficulty()` / `parse_difficulty_line()` / `difficulty_summary()` / `content_hash()`；`extract_episode_cards()`（裸行、卡片两形态）与 `_parse_archive_card()`（课程册，档位行在标题分支前认，防吞进标题）给卡加 `"difficulty"` 字段（缺省 `None`）；`analyze_markdown_structure()` 新增 `difficulties` 与 `content_sha256`；`MD_PARSER_VERSION` 保持 3（档位只加卡元数据，不动时长/门槛/卡集合，故不 +1，见代码注释） |
| `03_前端/learning/md_spec.py` | 新增 `clean_difficulty()`；`build_spec()` 每集有档位时写 `difficulty` 键、无档位时不写（老 MD 生成的规格逐字节不变）；`build_spec_from_cards()` 透传卡档位；`reconcile()` 规格写了档位才比对（规格 `B`、解析 `A`/未分档 → 报“难度档位与规格不一致”）；`SPEC_SCHEMA` 仍为 `STUDYCHECK_MD_SPEC_V1`（只加可选字段，不升版） |
| `tools/verify/check_episode_md.py` | `check_file()` 逐集明细行加 `difficulty`、结果加 `difficulties` 汇总与 `content_sha256`；非法档位行（形似 `- 难度：X` 但值不在 A/B/C）记 WARN（上限 10 行，不拦导入，与缺题面同口径）；`render_markdown()` 明细表加“难度”列、文件头加档位汇总行 |
| `02_后端/homework_web/dashboard/md_library.py` | 新增 `DIFFICULTY_LEVELS` / `DIFFICULTY_LINE_RE` / `normalize_difficulty()` / `count_difficulty_lines()` / `difficulty_summary_from_text()`；`_validate_single_card()` 与 `_validate_archive()` 返回值加 `difficulties`（A/B/C 行数 + `ungraded = 卡数 − 已分档数`）；上传即记进 `validation`，无模型字段、无迁移 |
| `02_后端/homework_web/dashboard/difficulty_views.py`（新建） | 独立视图模块：`dominant_tier()`（主档位 = 卡数最多档，并列 A > B > C，三档全 0 归未分档）、`summarize_item()`（优先取 validation 已记汇总，老条目按正文现算回退）、`group_entries()`（四组顺序固定、组内按标题排、空组保留）、`difficulty_board()`（教师/管理员角色，渲染新模板） |
| `02_后端/homework_web/templates/dashboard/teacher_md_difficulty.html`（新建） | 沿用 `teacher_md_library.html` 骨架（`extends base.html`）；只引用已存在路由名，不依赖待接入的新路由名 |
| `05_文档/逐集作业MD格式规范_v2_20261201.md`（新建，v1 文件不动） | v2 规范：§2.3 档位行、§2.5 规格 `difficulty` 字段与对账规则、§3 三档完整正例（真实 EVAL + 规格块，见 §四）、§4 档位反例、§6 体检口径、§7 读写位置表、§8 v1/v2 兼容 |
| `skills/video-study-md-builder/references/md-contract.md` | 补“Difficulty tier (SC-43, spec v2)”一节，指回 v2 文档 |
| `plans/REQ-SC43-routes.md`（新建） | 路由裁决请求：`teacher/md-library/difficulty/` → `difficulty_views.difficulty_board`，名 `teacher-md-difficulty`（`dashboard/urls.py` 红级，本任务只写 REQ 不落盘） |

未碰：`dashboard/urls.py`、`homework_web/urls.py`、`homework_web/settings.py`、
`migrations/**`、`web_desktop_app.py`、`desktop_app.py`、`web_ui_probe/index.html`、
`.gitleaksignore`、`.git/**`、`docs/handover/*`、`docs/evidence/PDF_COVERAGE_20261201.json/.md`
（改判建议见 §六，由总协调统一落盘）；未提交 git，未建 PR，未动生产服务与数据库，
未生成/停用任何令牌。

## 三、测试命令与结果（全部退出码 0）

Python 均为 `D:\Dev\StudyCheck\.venv-studycheck\Scripts\python.exe`；Django 测试环境变量：
`DJANGO_SECRET_KEY=ci-test-only-dummy-secret-key-not-for-production-20261201`、
`DJANGO_DEBUG=false`、`DJANGO_DATABASE_PATH=%TEMP%\sc43-test-db.sqlite3`、
`REVIEW_DATABASE_PATH=%TEMP%\sc43-test-review.db`（均指系统临时目录）。

| 命令（工作目录） | 结果 |
|---|---|
| `python.exe -m pytest tests\test_difficulty_tiers.py -q`（`03_前端`） | **11 passed**（0.37s） |
| `python.exe -m pytest tests\test_check_episode_md_difficulty.py -q`（`04_测试与联调`） | **5 passed**（0.26s） |
| `python.exe manage.py test dashboard.tests_md_library.DifficultyTierTests dashboard.tests_difficulty_views -v 1`（`02_后端/homework_web`） | **Ran 11 tests，OK**（0.77s；新后端测试 5 + 6） |
| 回归邻居：`python.exe manage.py test dashboard.tests_md_library -v 1` | **Ran 20 tests，OK**（3.28s，含新增 5） |
| 回归邻居：`python.exe -m pytest tests\test_check_episode_md_negative_cases.py tests\test_v20261109_md_spec_contract.py -q`（`04_测试与联调`） | **19 passed**（1.21s） |
| 回归邻居：`python.exe -m pytest tests\test_teacher_vetted_import.py tests\test_difficulty_selector.py -q`（`03_前端`） | **9 passed**（0.71s） |

新增测试 27 个（前端 11 + 体检 5 + 后端 11），邻居回归 48 个全绿。
全量回归未跑（由总协调最后统一跑）。

关键断言摘录：
- 三形态三档解析：裸行 `["A","B","C"]`、卡片 `["B","C"]`（小写 `b` 归一）、
  课程册 `["A","B",None,None,None]` 且档位行不进标题；
- 哈希含档位：`content_hash` 三档文档互异、与卡顺序无关、确定性；只改档位行
  全文 sha256 必变（后端上传对照，两份各存各的汇总）；
- 规格对账：规格 `B` 改 `C` 记 ERROR（含“难度档位”与集号）；老规格（无
  `difficulty`）+ 分档 MD 对账仍通过；`--write-spec` 补写规格带档位；
- 非法档位：`- 难度：D` 只 WARN“难度档位无法识别”，该集 `None`，ERROR 0；
- 老 MD：`test_old_md_all_ungraded`（卡 dict 除 `difficulty: None` 外与改动前
  一致）、`test_old_spec_has_no_difficulty_key`（老规格无 `difficulty` 键）。

## 四、老 MD 对照结果（SC-43-1）

方法：同一脚本 `tmp/sc43-baseline/baseline_a.py`（前端解析 + 体检 CLI）与
`baseline_b.py`（后端 `validate_markdown`）各跑两遍（改动前 `before`、改动后
`after`），4 份固定老 MD（逐集 2 集、逐集 + 评分块、逐集 + 规格块、课程册 6 卡），
逐叶 diff。原始 JSON 见本目录 `baseline_before.json`、`baseline_after.json`、
`baseline_backend_before.json`、`baseline_backend_after.json`。

| 夹具 | 改动前后差异（仅新增项） | 其余项 |
|---|---|---|
| old_episode（逐集 2 集） | 每卡 +`difficulty: None`；新增 `difficulties {A:0,B:0,C:0,ungraded:2}`、`content_sha256 e58a3835…` | errors/warnings/退出码 0/ok/kind/时长/题面/集号全部一致 |
| old_episode_eval（逐集 + 评分块） | 每卡 +`difficulty: None`；新增汇总与 `content_sha256 31eea4f5…` | 同上 |
| old_episode_spec（逐集 + 规格块） | 同 old_episode（`content_sha256` 与之相同 `e58a3835…`，规格块不计入卡内容哈希） | 规格对账仍通过，errors [] |
| old_archive（课程册 6 卡） | 每卡 +`difficulty: None`；新增汇总 `{ungraded:6}`、`content_sha256 937ae82d…` | 同上；体检 exit=1 前后一致（夹具本身复用同一题面触发“章节题面”ERROR，改动前后同一条） |
| 后端 validate（4 份） | 仅新增 `difficulties` 键 | ok/problems/cards/videos/format 全部一致 |

结论：老 MD 导入行为不变；新增的只是 `difficulty: None` 字段与汇总/摘要类新键。

v2 文档 §3 示例实测（`tmp/sc43-baseline/spec_v2_example.md`）：
`check_episode_md.py` 输出 `[提醒] 3 集，ERROR 0，WARN 1`（WARN 为集号跳号，
P048/P058/P068，与 v1 示例同口径）；解析出 P048/A、P058/B、P068/C，
`difficulties {A:1,B:1,C:1,ungraded:0}`。示例的 EVAL 与规格块均为真实可解内容。

## 五、已知口径差异（不拦结论）

- 后端 `difficulties` 按**行**计数，`ungraded = 卡数 − 已分档数`，卡数以后端自身
  卡识别（`CARD_RE` 只认 `HH:MM:SS`）为准；前端按**卡**计数、认 `MM:SS`。
  合规入库 MD（须过后端校验）两者一致。未过后端校验的 MD（如 `MM:SS` 逐集行）
  后端 `cards=0` 故 `ungraded=0`，前端则报实际集数——这是后端既有严格口径，
  非 SC-43 引入；看板只展示已入库条目，不受影响。
- 教师看板路由未接入（红级文件，REQ 待裁决），URL 直达待接入后复验；
  视图与模板已单测验证渲染（见 §三）。
- `verify_md_spec.py`（旧工具）未改：它忽略规格块未知字段，档位对账由
  `md_spec.reconcile()` 与 `check_episode_md.py` 承担。

## 六、改判建议（供总协调落盘 PDF_COVERAGE，本任务未直接改）

| 条 | 现状 | 建议改判 | 依据 |
|---|---|---|---|
| SC-43-1 | NOT RUN | **PASS** | §四基线对照：4 份老 MD 除新增字段/键外逐项一致 |
| SC-43-2 | NOT RUN | **PASS** | §三：三形态三档解析 + 哈希含档位，27 个新测试全绿 |
| SC-43-3 | NOT RUN | **PASS**（带剩余动作：路由接入后复验 URL 直达） | §三：看板视图 200 与分组渲染已单测；路由待裁决 |
| SC-43-4 | NOT RUN | **PASS** | §四：v2 文档已落盘，§3 示例实测 ERROR 0 |

核查表：`plans/SC-43-verify.md`；路由裁决：`plans/REQ-SC43-routes.md`。
