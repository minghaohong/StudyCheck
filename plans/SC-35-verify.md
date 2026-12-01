# SC-35 学生/教师学习仪表盘 · 实现验证

> 实现日期：2026-12-01｜分支：`release/0.13.0`｜HEAD：`b423cca`
> 工作根：`源码工作区\v0714-independent-20261024`
> 方案：`docs/evidence/SC-35/scope-plan-20261201.md`
> 实现顺序（总协调定）：#4 → #1 → #3 → #2；复用 `teacher_analytics` +
> `student_dashboard` 外壳，未新起一套。
> 结论档位只用 PASS / FAIL / BLOCKED / NOT RUN / N/A 五档。

## 结论总表

| # | 验收标准（任务书原文） | 操作 | 证据 | 结论 | 复核人 | 日期 |
|---|---|---|---|---|---|---|
| 1 | 用金标准数据（SC-23）验证每个指标，与手算一致 | 金标准数据逐项手算对照（完成率/按时率/有效时长/剩余/风险/正确率） | 见本条说明：完成率/按时率/有效时长/剩余/风险五项金标准手算全过；正确率无逐题数据，不可能 PASS（见原因） | BLOCKED | SC-35 worker | 2026-12-01 |
| 2 | 200 名学生 × 20 份作业下，教师仪表盘加载时间 ≤ 2 秒 | 200 学生 × 20 作业合成数据跑 teacher_api_analytics 计时 | 服务端 `teacher_api_analytics` JSON 耗时 1.399 秒（全量回归里复测 1.369 秒），见 §SC-35-2 | PASS | SC-35 worker | 2026-12-01 |
| 3 | 学生只能看到自己的数据（A 令牌请求 B 的数据返回 403） | 临时 urlconf 下令牌隔离测试（A 取 B 403 等 9 例） | 9 例令牌隔离测试全绿；路由已落盘（2026-12-01，主控）：`dashboard/urls.py` +5 行，reverse 实测 `/api/student/learning-dashboard`，`manage.py check` 0 issues；真实 urlconf 下重跑待补（见 §SC-35-3 末尾）；证据 `docs/evidence/SC-35/sc35-3-route-landing-20261201.md` | PASS | SC-35 worker | 2026-12-01 |
| 4 | 风险学生列表中每个人都显示「为什么被列入」 | 风险规则正例/反例 + API 层 + 模板层断言 | API 层＋模板层＋共用判定全过；教师浏览器真机目视待补（见 §SC-35-4 末尾） | PASS | SC-35 worker | 2026-12-01 |

## SC-35-1：BLOCKED

**结论：BLOCKED。** 六区块里五项已用金标准数据手算验证通过，唯独正确率
无数据可验——逐题对错无落库字段（`codex_result_parser.py` 只提整体分），
这是另一张卡（逐题判分落库）的前置工作，不是本卡能补的。按总协调口径，
仪表盘与报表对正确率一律返回 `None`（不展示），绝不编造数字。

已验证通过的五项（测试文件
`02_后端/homework_web/dashboard/tests_learning_dashboard.py`，11 例）：

| 指标 | 手算值 | 断言位置 |
|---|---|---|
| 完成率 | 目标 5 人、已交 4 人 → 80.0%，看板与报表同值；分母 0 → None；停用账号不进分母 | `test_completion_rate_golden`、`test_completion_rate_golden_with_assignment_filter`、`EmptyDenominatorTests` |
| 按时率 | 3 集里 2 集看完且在截止前收到回执 → 0.6667 | `test_on_time_rate_golden`（`build_insights`） |
| 有效时长 | 心跳序列手算：正常 20 秒、闲置 0 秒、空档（45 秒＞30 秒阈值）10 秒；按时率集有效秒合计 600×1.0＋600×1.0＋600×0.0＝1200.0 秒 | `test_effective_seconds_sequences`（`timer_store.evaluate_effective_seconds`，SC-33 同款序列）、`test_on_time_rate_golden` |
| 剩余 | 20 集里看完 12 集、作答 2 集 → 已识别 14 集、剩余 6 集；再加一集提交证据 → 剩余 5 集 | `test_remaining_golden`（`summarize_student_lineage`） |
| 风险 | 五项规则各一个正例、每人含非空 `detail`，看板与报表同一份判定 | `test_risks_have_reasons_and_match_reports`、`test_risks_negative_cases`（见 SC-35-4） |
| 正确率 | 看板与报表 `summary.accuracy_rate` 均为 `None`；不是拿分数或及格率冒充（自查均分另有字段） | `test_accuracy_rate_is_none` |

BLOCKED 原因（写清）：

- 正确率口径已定稿（`02_后端/docs/metrics.md` §4，按题计数），但实现缺口
  单列：逐题对错结果当前无落库字段（无 `is_correct` / `correct_count`），
  `codex_result_parser.py` 只提取整体 `score` / `max_score` / `passed`；
  metrics.md 明言「本期不新增逐题判分落库、不在任何页面展示正确率」。
- 要真验正确率数值，须先实现逐题判分落库——那是另一张卡的工作量。
- 另：SC-31 #7 同款依赖（冯思语真人逐个复算并留对比表）不在本卡做，
  实现方自算不能替代复核人复算。

2026-12-02 确认（A 组执行轮，铭浩“按照建议来”）：本期不做逐题判分落库，
本项维持 BLOCKED、留待下期；不要擅自落库，只做文字/状态确认，不写代码。
依据：`02_后端/docs/metrics.md` §4 原文「本期不新增逐题判分落库、不在任何
页面展示正确率」（2026-12-02 在 MING 当场复核，措辞未变）。证据
`docs/evidence/SC-35/sc35-1-20261202.md`。

## SC-35-2：PASS

**结论：PASS。** 计时口径（总协调定）：服务端 `teacher_api_analytics`
JSON 耗时为主断言，页面加载只作参考；合成数据固定种子（20261201）可复现。

- 测试文件：`02_后端/homework_web/dashboard/tests_learning_dashboard_perf.py`
  （2 例：主断言＋各段耗时分解）。
- 实测（MING，`manage.py test dashboard.tests_learning_dashboard_perf`，
  隔离跑）：**`teacher_api_analytics` 200×20 耗时 1.399 秒 ＜ 2.0 秒**；
  各段分解：`build_analytics`=1.344 秒、`build_reports`=1.375 秒。
- 全量回归里复测：**1.369 秒**（`D:\r2\sc35\run3.log`），两次均在 2 秒内，
  未触发优化（先测再改，不预设优化；risks 复用看板已算好的聚合，未另读
  一遍评审库）。
- 注意：余量不大（约 0.6 秒）。CI（windows-latest）计时与生产计时口径
  不同，CI 数字只能参考；生产/类生产环境计时须另行安排（方案 §八同款缺口）。

## SC-35-3：PASS

**结论：PASS。** 新端点 `GET /api/student/learning-dashboard`（视图
`02_后端/homework_web/dashboard/learning_dashboard_views.py`，全新只读端点，
DeviceToken 鉴权 → token.user → 只返回本人数据）。

- 测试文件：`02_后端/homework_web/dashboard/tests_student_token_scope.py`
  （9 例，临时 urlconf 验与 REQ 同一路由形态）。
- 覆盖：A 令牌取 A 数据 200（只含 A 的行：2 条记录、完成率 50.0%、
  低分风险 1 条）；B 令牌取 B 数据 200（完成率 100.0%、无风险）；
  **A 令牌请求 B 的数据 403**（姓名与学校参数都测）；撤销后 401；
  无令牌 401；空 Bearer 401；伪造令牌 401；教师令牌 403；
  指定作业只返回该作业（key-A 100.0% / key-B 0.0% / 未知作业 404）；
  正确率一律 None；有谱系时剩余给数（20 集剩 6 集）、无谱系时 None。
- 路由已落盘（2026-12-01，主控）：`dashboard/urls.py` +5 行，reverse 实测 `/api/student/learning-dashboard`，`manage.py check` 0 issues，`tests_student_token_scope` 9 passed（临时 urlconf）；裁决 `plans/REQ-SC35-ROUTE.md` 已闭合。仍须在真实 urlconf 下重跑 `dashboard.tests_student_token_scope`（该测试文件内的临时 urlconf 与真实路由同形；是否改回真实 urlconf 由主控定，见 REQ 文件 §四）——列为后续复验，不阻塞本项。证据 `docs/evidence/SC-35/sc35-3-route-landing-20261201.md`。

## SC-35-4：PASS

**结论：PASS。** 风险列表用报表侧五项规则并带详情（`detail`＝列入原因），
仪表盘与报表共用同一份判定。

- 改动：
  - `02_后端/homework_web/dashboard/reports.py`：风险构造抽成共用函数
    `build_risks()`（唯一实现），`build_reports` 改调它，返回值不变
    （旧逻辑原样搬入，未改任何判定与文案；`git diff` 已核对）。
  - `02_后端/homework_web/dashboard/analytics.py`：`build_analytics`
    返回值加 `risks` 键（复用已算好的 per_student 聚合，不另读评审库），
    `summary` 加 `accuracy_rate: None`；`teacher_api_analytics` 零改动
    （payload 已含 risks）。
  - `02_后端/homework_web/templates/dashboard/teacher_analytics.html`：
    加「风险学生／为什么被列入」区块（学校／姓名／列入原因三列），
    复用报表页结构、用看板自有样式类。
- 测试（`tests_learning_dashboard.py` 内）：五项规则各一个正例且 detail
  与手算文案逐字一致（未提交／最近两次 55.0/50.0／30 天未提交／教师退回／
  自查 90.0 与教师 60.0 相差 30.0 分），看板与报表同一份判定
  （`test_risks_have_reasons_and_match_reports`）；反例（只交一次不算连续
  低分、昨天交过不算不活跃、偏差 2 分不算背离）；
  API 层（`test_teacher_api_analytics_includes_risks`）与模板层
  （`test_teacher_analytics_page_renders_risk_reasons`：页面含「为什么被列入」
  「列入原因」与王五的列入原因）。
- 残留：教师浏览器上真实看到「为什么被列入」，需教师端 GUI 走通
  （方案 §八同款缺口，API＋模板测试只证明原因列存在）。

## 回归

全量命令（MING，测试环境变量：假 secret key、`DJANGO_DEBUG=false`、
临时 DB 路径，不碰真实 DB）：

```powershell
$env:DJANGO_SECRET_KEY = 'test-only-sc35-secret-key-20261201'
$env:DJANGO_DATABASE_PATH = 'D:\r2\sc35\test_full.sqlite3'
$env:REVIEW_DATABASE_PATH = 'D:\r2\sc35\no-such-review.db'
$env:DJANGO_DEBUG = 'false'
D:\Dev\StudyCheck\.venv-studycheck\Scripts\python.exe manage.py test dashboard -v 1
```

结果：**Ran 608 tests in 235.414s，OK，退出码 0**（日志 `D:\r2\sc35\run3.log`）。
608 例含本卡新增 22 例（新模块隔离跑亦全绿，见下）与全部既有 dashboard 测试。

新模块隔离跑（同环境变量）：

```powershell
D:\Dev\StudyCheck\.venv-studycheck\Scripts\python.exe manage.py test dashboard.tests_learning_dashboard dashboard.tests_student_token_scope dashboard.tests_learning_dashboard_perf -v 2
```

结果：**Ran 22 tests in 68.604s，OK，退出码 0**（日志 `D:\r2\sc35\run2.log`）。

冒烟（#4 重构后、写新测试前）：

```powershell
D:\Dev\StudyCheck\.venv-studycheck\Scripts\python.exe manage.py test dashboard.tests_p2 dashboard.tests_sc23_completion_rate dashboard.tests_sc23_active_students -v 1
```

结果：**Ran 51 tests in 23.668s，OK，退出码 0**（日志 `D:\r2\sc35\run1.log`）。

## 改动文件清单

| 文件 | 改动 |
|---|---|
| `02_后端/homework_web/dashboard/reports.py` | 抽共用 `build_risks()`；`build_reports` 改调它；summary 加 `accuracy_rate: None` |
| `02_后端/homework_web/dashboard/analytics.py` | 返回值加 `risks`；summary 加 `accuracy_rate: None`；per_student 加 timeline/dates 供 risks 复用 |
| `02_后端/homework_web/templates/dashboard/teacher_analytics.html` | 加风险原因区块 |
| `02_后端/homework_web/dashboard/learning_dashboard_views.py` | 新建：学生令牌仪表盘视图＋取数 |
| `02_后端/homework_web/dashboard/tests_learning_dashboard.py` | 新建：SC-35-1 金标准＋SC-35-4 风险测试（11 例） |
| `02_后端/homework_web/dashboard/tests_student_token_scope.py` | 新建：SC-35-3 令牌隔离测试（9 例，临时 urlconf） |
| `02_后端/homework_web/dashboard/tests_learning_dashboard_perf.py` | 新建：SC-35-2 性能测试（2 例） |
| `plans/REQ-SC35-ROUTE.md` | 新建：路由裁决文件（待主控落盘） |
| `plans/SC-35-verify.md` | 本文件 |

未动：全部红级文件（`homework_web/urls.py`、`homework_web/settings.py`、
`dashboard/urls.py`、`migrations/**`、`web_desktop_app.py`、`desktop_app.py`、
`web_ui_probe/index.html`、`.gitleaksignore`、`.git/**`）；未动
`docs/evidence/PDF_COVERAGE_20261201.json/.md`、verify-count json、
release-checklist；未提交/推送 git；未动生产服务与数据库；未生成/停用任何
令牌；未删/挪任何 zip；未建 PR；未碰 `docs/handover/*`。

## 仍需总协调落盘

1. 路由：按 `plans/REQ-SC35-ROUTE.md` 在红级 `dashboard/urls.py` 落
   `GET /api/student/learning-dashboard` → `learning_dashboard_views.student_learning_dashboard`。
2. 落盘后在真实 urlconf 下重跑 `dashboard.tests_student_token_scope`（见 REQ §四）。
3. SC-35-1 的 BLOCKED 项（正确率）：2026-12-02 铭浩定本期不做，维持 BLOCKED、
   留待下期；下期开工时再做逐题判分落库那张卡，冯思语真人复算
   （SC-31 #7 同款）另行安排。本期不要擅自落库。
4. SC-35-2 的生产/类生产环境计时与 SC-35-4 的教师浏览器 GUI 目视，按方案
   §八另行安排。
