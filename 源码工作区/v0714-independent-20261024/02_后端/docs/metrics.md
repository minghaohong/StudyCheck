# StudyCheck 指标定义表（SC-31 · 唯一真相）

> **状态**：口径定稿文档。H1 / H2 / H3 / SC-23 / SC-33 / SC-34 的所有数字必须先在本表找到定义再实现；本文**只定口径，不改实现**。
> **落点**：`02_后端/docs/metrics.md`（贴 Django 项目，不落仓库根）。物理路径 `源码工作区/v0714-independent-20261024/02_后端/docs/metrics.md`。
> **基线**：`release/0.13.0`（R1 收口 `8052f28`）。黄恩琪草案基线 `baseline-0.12.1` / `b12cb5f` 仅作历史来源，不作为本表依据。
> **依据**：任务书 SC-31 行（`20261130_按项目任务书_整体完成进度.md:86`）、`plans/SC-31-verify.md`、`sc_split/04_黄恩琪.md`、`20261123_按时率统计口径_需求定稿`、《04_黄恩琪_任务书_v2_20261125》§三、黄恩琪草案 `交付文档/docs/metrics.md`、`docs/contracts/repair_queue.md`（H2 指标来源）、R2 任务卡 T-B2 / T-B3 已拍板口径。
> **维护人**：黄恩琪（定义维护）；分歧项的采纳/修订/删除记录见 `docs/evidence/SC-31/metrics-crosscheck.md`。
> **约束**：示例全部为造数据，不含真实学生信息。逐条对照与裁决理由见上述 crosscheck 文件。

### 通用约定（适用于下列全部指标）

1. **停用账号不进分母**：分母名单由 `selectors.active_students()` 提供，已排除 `user__is_active=False` 的账号；分母为 0 时一律返回「未设置」（`None`），**不以百分数形式显示完成或未完成**。
2. **分母唯一实现**：全平台"什么算在册学生"只认 `selectors.active_students()`（当前 release 落点 `selectors.py:44`）。`dashboard/analytics.py`、`dashboard/reports.py` 不得自带 `Profile.objects.filter(role=STUDENT, ...)` 私有过滤；`audience.py:43` 的同义定义由 T-B2 收口，收口前本表以 `selectors.py:44` 为准。
3. **延期口径**：以顺延后的新截止时间为准（新截止晚于原截止才算顺延）；只认 `answer_window_requests` 中已批准且已领取的 grant 窗口，提交须落在 `grant_started_at ≤ received_at ≤ grant_expires_at` 内才享受，窗口外回退原 `deadline_at`；个人迟交不改变截止时间。
4. **跨库关联**：学生按「姓名（+学校）」关联，作业按标题（`review_results.assignment_name`）关联；同名撞车（同名不同校/不同身份）一律标 `needs_manual_match` 转人工，不静默合并、不任选一条；不引入学号，不用 `assignment_key` 直连。
5. **提交时间**：以服务端接收时间为准，落库字段优先级 `checked_at → updated_at → created_at`（取第一个非空），统一转 UTC 后比较。
6. **时间基准（SC-33 拍板）**：累计有效秒数一律以服务端 `server_epoch` 为基准（即 `apply_heartbeat` 现有 `server_now`）；客户端时间戳只作审计，不用于累计。
7. **时长分母优先级（D1 禁兜底）**：门槛分母按「配置 `duration` → `video.duration` → 平台接口」取；取不到写 `duration_unknown=true`，**不猜、不写 0、不回落**。禁用可能为 0 的 `required_seconds`，禁 1200 兜底。
8. **百分率书写规范**：本表每个百分率均写明分子与分母；禁止出现无公式定义的「正确率」「完成率」「按时率」裸词。比例统一 `round(100 × 分子 ÷ 分母, 1)`，分母 ≤ 0 时返回 `None`。

**口径变更记录（追加，冲突时以最新一条为准）**

| 日期 | 指标 | 变更内容 | 拍板人 |
|---|---|---|---|
| 2026-12-01 | 全部 | 草案基线 `b12cb5f` 换为 `release/0.13.0`；代码行号引用按当前分支核正 | 主控 |
| 2026-12-01 | 完成率 / 按时率 | 分母唯一实现写死为 `selectors.active_students()`，禁私有重写 | 主控（T-B2） |
| 2026-12-01 | 有效时长 | 空档阈值 30.0 秒（旧 15 秒作废）；时间基准改服务端 `server_epoch`；禁 1200 兜底 | 主控（T-B3 / D1–D5） |
| 2026-12-01 | 正确率 | 由「本期搁置、待拍板」改为按题计数口径定稿；实现缺口单列 | 主控（D9） |
| 2026-12-01 | 风险 | 两套标记并存不改口径，明确各自适用场景；H2 `affected_students` 独立边界 | 主控 |

---

## 1. 完成率（completion_rate）

- **名称**：完成率（英文键 `completion_rate`；别名 `completion`）。
- **公式**：分子 `done` = 目标名单中被判定为"完成"的学生（人数，或 `(学校, 姓名)` 身份集合且先与分母取交并去重）；分母 `total` = 目标名单人数（经 `active_students()` 排除停用）；`完成率 = round(100 × |done ∩ total| ÷ |total|, 1)`（百分数，1 位小数）。例（造数据）：应交 8 人、完成 6 人 → 分子 6 / 分母 8 → `75.0%`。
- **数据源**：分母名单唯一实现 `dashboard/selectors.py::active_students()`（当前 `selectors.py:44`）；身份归一 `selectors.identity_key(school, name)`、计数 `selectors._as_count()`；完成人数由上游判定后传入。除法口径目标落点 `dashboard/selectors.py::completion_rate`（草案 `selectors.py:36` 的引用在当前 release 尚未落库，属实现分歧，见 crosscheck）；页面文案 `completion_rate_text()`（`None` →「未设置」）。
- **口径边界**：`|total| ≤ 0` → 返回 `None`，页面显示「未设置」，禁 `total or len(done)` 兜底；分子集合里不在分母名单的人不计入；`scope` / `window` 只作回溯标记、不参与计算；分母严禁另写 `Profile.objects.filter(role=STUDENT)`（T-B2 收口项）；本函数不连库。
- **谁消费**：教师端所有「完成率」KPI 与报表页；H2 聚合视图；SC-34 看板取数口径；SC-23 金标准测试（`build_analytics()` 与 `build_reports()` 同作业同值断言）。
- **反例**：分母 0 人算成 `100.0%` 或 `0.0%`——错，须 `None`「未设置」；分母 8 人、完成集合 6 人但其中 2 人已停用，仍按分子 6 / 分母 8 = `75.0%`——错，须先取交集，分子 4 / 分母 8 = `50.0%`；在 `analytics.py` 私有过滤出名单当分母——错，口径不唯一。

## 2. 按时率（on_time_rate）

- **名称**：按时率（英文键 `on_time_rate`；判定函数 `is_on_time`，有效截止 `effective_deadline`）。
- **公式**：分子 `on_time` = 在用账号应交人数中经 `is_on_time()` 逐个判定为"按时"的人数；分母 `eligible` = 在用账号应交人数（同完成率分母）；`按时率 = round(100 × on_time ÷ eligible, 1)`，等价于 `completion_rate(done=on_time, total=eligible)`。单个学生"按时"须**同时**满足：① 视频完成（`effective_watch_ratio ≥ 0.85` 且 `max_position_ratio ≥ 0.90`，恰等于算完成，以服务端记录为准）；② 提交按时（服务端 `received_at ≤ effective_deadline`，恰等于算按时）。例（造数据）：应交 10 人、按时 7 人 → 分子 7 / 分母 10 → `70.0%`。
- **数据源**：判定与阈值在 `dashboard/on_time_readonly.py`（`WATCH_EFFECTIVE_MIN=0.85`、`WATCH_POSITION_MIN=0.90`，当前 `:61-62`；草案引用 `selectors.py:235` 与 `:94-95` 在当前 release 不存在，见 crosscheck）；延期取 `answer_window_requests`（`student_name`/`school_name`/`status`/`grant_state`/`grant_started_at`/`grant_expires_at`，要求 `status='approved'` 且 `grant_state∈{'', 'active'}`，不再用 `extension_due_at`）；必看清单取 `personal_episode_lineage.json` 的 `students[*].episodes`（`required_episodes()`，生产库 `required_videos` 全空，不用）；观看比例取 `learning_sessions.effective_seconds` 与 `learning_heartbeats.position_seconds`（**只认 `accepted=1`**），比例分母取谱系时长 `duration_seconds`/`video_duration_seconds`/`duration`；提交取 `review_results`（`student_name`/`school_name`/`assignment_name`/`checked_at`/`updated_at`/`created_at`）。
- **口径边界**：与完成率是同一族指标（完成率加时间条件），不是互不相干的另一个数；分母为空 → `None`「未设置」；停用账号即使有提交也不进分母；只满足"视频看完"或只满足"按时提交"之一不算按时；客户端自报观看比例不算；延期窗口外必须回退原 `deadline_at`，不得沿用 `grant_expires_at`；自查分百分率 `score_percent`（分子 `score` / 分母 `max_score`）与及格率 `pass_rate`（分子 = 自查分 ≥ 60 的人数 / 分母 = 有自查分人数）都不是按时率，禁止替代。
- **谁消费**：教师端按时率 KPI（学习罗盘下区域，样式由冯思语负责、本表只供数据）；只读聚合接口 `GET /api/assignments/insights/`（待端点确认后对接）；H2 / SC-34 的按时率派生视图；SC-23 金标准测试中完成率与按时率同值断言。
- **反例**：视频看完但 `received_at` 晚于有效截止就算按时——错：须两条件同时满足；原截止 12-03、grant 窗口 12-04~12-06、12-07 提交仍按 `grant_expires_at=12-06` 判按时——错：窗口外回退 12-03，判未按时；用客户端 `position_seconds` 自报比例判视频完成——错：以服务端 `accepted=1` 记录为准；把 `pass_rate`（分子 = 自查分 ≥ 60 人数 / 分母 = 有自查分人数）当按时率——错：那是及格率。

- **日报代理口径（I10-20261208，认领级代理按时率，仅日报用）**：日报 `sc31.on_time_rate_claims` 用的代理口径，不是本节上述真按时率。公式：分母 `due` = 截止日早于日报日的认领数（取 `deadline_at` 的日期部分）；分子 `completed` = 其中状态为已完成的认领数；`pct = round(100 × completed ÷ due, 1)`。无已过截止的认领时返回 `available: False`，不编数字（2026-12-07 干跑即如此：当日认领全为 0，按时率不可用）。
- **代理口径的缺口（须如实标出）**：`ClaimRecord` 没有 `completed_at`（完成时刻）字段，只有 `claimed_at` / `start_at` / `deadline_at` / `withdrawn_at`——截止后才完成的认领也计入分子，分不出“按时完成”和“逾期后补完”。真按时率要等 `ClaimRecord` 补 `completed_at` 字段（后续步骤，非本批）或作业级截止数据。作业级目前算不出来：`dashboard_assignment` 仅 5/15 行有 `deadline_at` 且全是 10 月测试数据，评审 `assignment_key` 与 `dashboard_assignment.assignment_id` 对不上（E2E 除外）。
- **反例**：把本代理口径的数字写进教师端按时率 KPI 或当成本节真按时率展示——错：两者定义不同，代理口径只在日报里标明“代理口径”后使用；无已过截止认领时写一个 0% 或 100%——错：须写不可用、不编数字。

## 3. 有效时长（effective_seconds / effective_duration）

- **名称**：有效学习时长（英文键 `effective_seconds`；比例口径 `effective_watch_ratio`）。
- **公式**：有效时长 = Σ `learning_sessions.effective_seconds`（按学生 / 按天 / 按会话汇总，取范围内所有会话有效秒数之和）。`effective_watch_ratio = round(100 × 分子(有效秒数合计) ÷ 分母(谱系视频时长合计), 1)`；分母 = Σ 必看集视频时长（`duration_seconds` / `video_duration_seconds` / `duration`），时长缺失或 ≤ 0 的集跳过并列入 `unusable_episodes`；全部不可用时分母 = 0 → 比例返回 `None`。例（造数据）：有效秒数合计 3600 秒 / 谱系时长合计 4000 秒 → `90.0%`。
- **数据源**：`learning_sessions` 表字段 `session_id` / `student_id` / `effective_seconds`（独立 SQLite `learning_sessions.db`）；`learning_heartbeats` 表字段 `session_id` / `video_key` / `position_seconds` 与过滤字段 `accepted`（=1）；视频时长取 `personal_episode_lineage.json` 谱系集字段；判定产物落 `receiver/timer_store.py::evaluate_effective_seconds`（T-B3 已接线，2026-12-01 62d4825）；只读实现 `dashboard/on_time_readonly.py::watch_summary()`（`mode=ro`）。
- **口径边界**：本表只写口径，判定细节归 SC-33：有效 = 窗口在前台 且 视频在播放（或作答页有输入）且最近 120 秒有交互 且 倍速 ≤ 2.0；拖动跳过不计；同一片段重复观看最多计 2 次；**心跳空档阈值 30.0 秒**（旧 15 秒作废），间隔 > 30.0 秒的空档不计；时间基准为服务端 `server_epoch`，客户端时间戳只作审计；**禁 1200 兜底**、禁 `required_seconds` 兜底；时长分母优先级「配置 `duration` → `video.duration` → 平台接口」，取不到写 `duration_unknown=true`；只认 `accepted=1` 的心跳参与下游统计；D5 约束：`duration` 双向改声明值，`max_position`/`last_position` 单向钳 `min(现值, 声明)`，`watched_seconds` 不钳，判定只信 `video_duration_seconds`。
- **谁消费**：学生端「今日有效时长」展示；教师端进度/按时率中作为 `effective_watch_ratio` 的分子；SC-34 研发错误看板的观看时长派生项；H2 聚合视图中观看比例字段。
- **反例**：把 `required_seconds=1200` 当分母（41 秒卡要求看满 20 分钟，自查 `58.4%`（分子 = 24 秒 / 分母 = 41 秒）永不自愈）——错：分母须取谱系真实时长；用客户端时间戳把跨 30 秒空档的两段心跳接起来累计——错：基准是服务端 `server_epoch` 且空档不计；把未 `accepted=1` 的心跳计入有效秒数——错：只认已接收记录。

## 4. 正确率（accuracy_rate）

- **名称**：正确率（英文键 `accuracy_rate`；**按题计数口径**，已定稿）。
- **公式**：分子 `correct_items` = 本次作答中经结构化逐题判分判定为"答对"的题目数（每题须有可判分参考答案）；分母 `answerable_items` = 本次作业应作答且可判分的题目数（取 MD 隐藏评分块 `questions[]` 中含 `reference_answer` / `points` 的题目总数，排除不可判分题）；`正确率 = round(100 × correct_items ÷ answerable_items, 1)`。`answerable_items = 0` → 返回 `None`「未设置」。按题计数，不按作答次数，不按分值加权（加权口径须另行拍板并追加变更记录）。例（造数据）：答对 9 题 / 可判分 12 题 → `75.0%`。
- **数据源**：可判分题清单来自 MD 隐藏评分块 `questions[].reference_answer` / `points`（`md_library.py`），当前仅喂给 Codex 语义判分提示词；逐题对错结果**当前无落库字段**（无 `is_correct` / `correct_count`），`codex_result_parser.py` 只提取整体 `score` / `max_score` / `passed`；`dashboard/grading.py` 的 `score_percent`（分子 `score` / 分母 `max_score`）与 `dashboard/reports.py` 的 `pass_rate`（分子 = 自查分 ≥ 60 的人数 / 分母 = 有自查分人数）是分数类指标，不是本指标。
- **口径边界**：口径已定稿，实现缺口单列——本期**不新增逐题判分落库、不在任何页面展示正确率**；在数据具备前，报表/卡片不得把 `score_percent` 或 `pass_rate` 标成「正确率」；不得用「本期搁置」为由留空公式或留「待拍板」；任何按次、按分值的口径变更须走文末变更记录并写明拍板人。
- **谁消费**：目标消费者为教师端报表 / 卡片进度中的「题目掌握情况」位（当前无独立展示位）；H2 聚合视图、SC-34 看板在逐题判分落库前不得引用本指标；不得与 `pass_rate` 共用同一展示文案。
- **反例**：把 `score_percent = 分子 score=85 / 分母 max_score=100 = 85.0%` 写成「正确率 85.0%」——错：分子是得分不是答对题数；把 `pass_rate = 分子 自查分≥60 人数 / 分母 有自查分人数` 写进正确率列——错：那是及格率；分母用「作答总次数」套按题公式——错：按题口径分母是可判分题数。

## 5. 剩余（remaining_video_count / remaining_assignment_count）

- **名称**：剩余（视频维 `remaining_video_count`；作业维 `remaining_assignment_count`；汇总键 `remaining`）。
- **公式**：视频维 `remaining_video_count = target_video_count − recognized_unique_count`，其中 `recognized_unique_count = min(target, max(已识别完成集数, calibrated_floor))`（已识别完成 = 自报 / 云端 / 校准 / 实测观看 / 填答 / 提交等证据去重后的并集，`calibrated_floor` 为教师校准底数且受 `target` 上限约束）；作业维 `remaining_assignment_count = max(0, total − current)`；汇总 `summary.remaining = Σ 各学生 remaining_video_count`。例（造数据）：必看 20 集、已认定 12 集 → 视频维剩余 8 集。
- **数据源**：`dashboard/course_lineage.py::summarize_student_lineage()`（`target_video_count` / `recognized_unique_count` / `remaining_video_count`，当前 `:166/:181/:182`）；`dashboard/personal_lineage.py`（`summary.remaining`，当前 `:136`）；`dashboard/homework_baseline.py`（`remaining_assignment_count`，当前 `:221`）；`personal_episode_lineage.json` 的 `students[*].episodes` 及视频时长字段。关联按姓名 + 学校，撞车标 `needs_manual_match`。
- **口径边界**：视频维分母是谱系必看集数，**不是在看视频数**；算时长比例时分母用谱系时长（`duration_seconds` / `video_duration_seconds` / `duration`），不许用可能为 0 的 `required_seconds`，时长缺失/≤0 的集跳过，全部不可用时比例返回 `None`；本指标是按人统计的计数型指标，无人员分母；`pacing` 按设定的 `start_date → due_date`（默认 14 天内）计算，不进剩余公式。
- **谁消费**：教师端个人逐集续学 / 谱系页 `teacher/personal-lineage/`（接口 `teacher/api/personal-lineage`）；`dashboard/group_learning_analytics.py` 的 `remaining` 汇总；个人链路「还剩多少没完成」的全部展示。
- **反例**：把"正在观看的视频数"当分母算剩余——错：分母是谱系必看清单总数；某集 `required_seconds=0` 就把该集时长分母记 0 并算比例——错：时长分母按谱系 `duration_seconds`（如 600 秒）计；对同名不同校的两人直接合并剩余数——错：须标 `needs_manual_match`。

## 6. 风险（risk / learning_risk / risks）

- **名称**：风险标记（报表侧 `risks`，含 `not_submitted` / `low_streak` / `inactive` / `returned` / `score_gap`；分组侧 `learning_risk`）。风险不是一个数，而是一组「低于/超过阈值」的标记。
- **公式**：报表侧逐项判定——`not_submitted` = 无任何提交记录（高）；`low_streak` = 提交 ≥ 2 次且最近两次自查分均 `< LOW_SCORE_LINE`（60.0）；`inactive` = `(今天 − 最后一次提交日期).days > INACTIVE_DAYS`（14）；`returned` = 教师结论 `decision_code = TeacherFeedback.Decision.RETURNED`（高）；`score_gap` = `|自查分 − 教师分| ≥ DEVIATION_LINE`（20.0）。分组侧 `learning_risk`：令 `rate = round(100 × 分子 recognized_unique_count ÷ 分母 target_video_count, 1)`，`behind_count > 0` 或 `rate < 60.0%` → 「高」；否则 `rate < 80.0%` → 「中」；否则「稳」；分母 `target_video_count = 0` 时该比例比较不触发（`target and done/target < 阈值`）。例（造数据）：自查 55、50 两次 → `low_streak`；距上次提交 15 天 → `inactive`；自查 90、教师 65，差 25 ≥ 20 → `score_gap`。
- **数据源**：`dashboard/reports.py`（`RISK_LABELS` / `RISK_LEVELS`、阈值常量 `LOW_SCORE_LINE=60.0` / `INACTIVE_DAYS=14` / `DEVIATION_LINE=20.0`；`build_report` 中 `risks` 构造）；`dashboard/group_learning_analytics.py`（`learning_risk`、`at_risk`，阈值 `LOW_RATE_LINE=0.6` / `MID_RATE_LINE=0.8`）；底层表 `review_results`（自查分 / 教师分 / 提交日期）、`TeacherFeedback`（`decision_code`）、谱系 `target_video_count` / `recognized_unique_count` / `pacing.behind_count`。
- **口径边界**：风险为标记型指标，无人员分母；报表侧逐人逐项判定后汇总 `count`，分组侧 `at_risk` = 满足高风险条件的人数；两套标记**并存不改口径**，各自适用场景固定——报表侧用于教师教学报表「风险学生」区块，分组侧用于分组/个人学习分析页，同一学生两处标签不同不算错误；本指标与 H2 清单的 `affected_students`（`docs/contracts/repair_queue.md` §3.1，≥0，0 表示仅自动巡检触发、无真实学生受影响）是**不同口径**：前者是个人状态标记，后者是一条待修复视频影响的人数计数，SC-34 排序用后者，不得混用；风险阈值为代码常量，是否后台可配 + 审计未定，不自行拍板。
- **谁消费**：教师端教学报表 `/teacher/reports/`（接口 `/teacher/api/reports`，含「风险学生」区块与导出）；分组 / 个人学习分析页（学习风险标记）；SC-34 看板用 H2 `affected_students` 做排序，不消费本标记。
- **反例**：把分组侧 `learning_risk` 的 `rate`（分子 `recognized_unique_count` / 分母 `target_video_count`）与报表侧 `pass_rate`（分子 = 自查分 ≥ 60 人数 / 分母 = 有自查分人数）混成同一个「完成率」——错：分子分母都不同；`target_video_count=0` 时仍算 `rate=0` 并判「高」——错：分母 0 不触发该比较；把 H2 `affected_students=0` 的巡检条目解读为「0 个风险学生」——错：它表示该条仅自动巡检触发，与风险标记无关。
