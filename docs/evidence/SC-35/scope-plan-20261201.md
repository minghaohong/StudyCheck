# SC-35 学生/教师学习仪表盘 · 可行性评估与实现方案

> 评估日期：2026-12-01｜分支：`release/0.13.0`｜HEAD：`b423cca`
> 工作根：`源码工作区\v0714-independent-20261024`
> 性质：**只评估出方案，不写实现代码**。本文件为方案文档，不新建 `plans/SC-35-verify.md`（实现轮次再建）。
> 口径来源：验收原文取自 `文件库/板块交付/20261130_汇总/_分人验收/04_黄恩琪.md:138-147`
> （逐卡表，证据来源注为 PDF 任务书切片 `sc_split/04_黄恩琪.md`；任务书 2026-11-21 PDF 第六部分原文）。
> 2026-11-21 PDF 原件未在 git 跟踪文件内找到（`git ls-files` 全量 2794 文件无此 PDF），
> 故以分人验收逐卡表引用的原文为准；若实现轮次拿到 PDF 原件，需逐字复核一次。
> 摘要对照：`docs/evidence/PDF_COVERAGE_20261201.json` SC-35（4 条 NOT RUN，本期不做）。

## 一、验收原文（逐条）

| # | 验收标准（原文） |
|---|---|
| SC-35-1 | 用金标准数据（SC-23）验证每个指标，与手算一致 |
| SC-35-2 | 200 名学生 × 20 份作业下，教师仪表盘加载时间 ≤ 2 秒 |
| SC-35-3 | 学生只能看到自己的数据（A 令牌请求 B 的数据返回 403） |
| SC-35-4 | 风险学生列表中每个人都显示「为什么被列入」 |

补充口径（分人验收同节小结）：SC-35 有**六个区块**（对应 `metrics.md` 六指标：完成率、按时率、
有效时长、正确率、剩余、风险）；步骤①要求"先在 metrics.md 补齐每个指标定义"。
该步骤截至 2026-12-01 已由 SC-31 完成（见 SC-35-1 现状行）。

## 二、现状映射表

总体结论：**三张卡中最接近完成**。仪表盘壳与数据层大半在位，缺的是金标准验证 harness、
性能测试、令牌鉴权端点，以及把已有的风险明细接进仪表盘。
纠正旧说法：PDF 覆盖表与分人验收（11-30）写"全库无仪表盘视图"，在当前分支已不成立——
教师数据看板（`teacher_analytics`）、教师总览（`teacher_dashboard`）、学生端（`student_dashboard`）、
教学报表（`teacher_reports`）均已在位；缺的是 SC-35 定义的"学生/教师学习仪表盘"六区块完整形态与四条验收。

| 验收条 | 判定 | 现状证据（已读代码，行号为当前分支实测） |
|---|---|---|
| SC-35-1 金标准验证每个指标 | 需新建（验证 harness）＋部分已存在（口径） | 口径层已存在：`02_后端/docs/metrics.md` 六指标已定稿（SC-31 verify 6/7 PASS，#7 冯思语复算 N/A 待真人；`R1_R2_verify_matrix.md` R2-B4：6 指标/30 字段 PASS）。验证层需新建：现有金标准测试只覆盖完成率/按时率（`dashboard/tests_sc23_completion_rate.py`、`tests_sc23_active_students.py`；SC-23 #1 PASS，9 例新测＋4 例分母回归＋p2/day_matrix/v060 71 例全过），未覆盖六区块。逐指标现状见下表。 |
| SC-35-2 200×20 ≤2 秒 | 需新建（性能测试＋可能优化） | 无性能测试、无模拟数据集、无计时断言（全库 grep perf/benchmark/locust 0 命中）。仪表盘现有实现为 Python 层多遍全量聚合（见 §二附表），200×20 下能否 ≤2 秒未知，须实测。 |
| SC-35-3 A 令牌取 B 数据 403 | 需新建（令牌鉴权端点） | 会话端权限已存在、令牌端缺失（见下表）。 |
| SC-35-4 风险列表显示列入原因 | 已存在（报表页）／需改动（仪表盘页） | 风险明细已在报表侧完整实现（`reports.py` risks 五项＋每人 `detail` 字符串，`teacher_reports.html` 已渲染"说明"列，`teacher_api_reports` JSON 已含 risks）；仪表盘侧只显示风险标签、无原因（`teacher_analytics.html` 仅 `learning_risk` 高/中/稳），`teacher_api_analytics` payload 无 risks。 |

### SC-35-1 六区块逐指标现状

| 区块/指标 | 口径（metrics.md） | 计算实现 | 金标准验证 | 判定 |
|---|---|---|---|---|
| 完成率 | §1 定稿 | `selectors.completion_rate`（唯一实现，`selectors.py:68`）；`build_analytics`/`build_reports`/`group_learning_analytics` 均调它 | 有（SC-23 金标准测试） | 已存在 |
| 按时率 | §2 定稿 | `dashboard/on_time_readonly.py`（`WATCH_EFFECTIVE_MIN=0.85`、`WATCH_POSITION_MIN=0.90`）＋只读聚合 `GET /api/assignments/insights/` | 有（SC-23 金标准测试覆盖按时率同值断言） | 已存在 |
| 有效时长 | §3 定稿 | `receiver/timer_store.py::evaluate_effective_seconds`（:925）；`learning_sessions`/`learning_heartbeats`（`accepted=1` 才计） | 有（SC-33 #1：8 种心跳序列与手算一致，13 项 OK） | 已存在 |
| 正确率 | §4 定稿（按题计数） | **无**：逐题对错无落库字段（`codex_result_parser.py` 只提整体分）；metrics.md 明言"本期不新增逐题判分落库、不在任何页面展示正确率" | 无（无数据可验） | 需外部条件（见 §八） |
| 剩余 | §5 定稿 | `course_lineage.py::summarize_student_lineage`、`personal_lineage.py`、`homework_baseline.py`、`group_learning_analytics.py`（`remaining` 汇总） | 无（未对仪表盘断言） | 需新建（测试） |
| 风险 | §6 定稿（两套并存） | 报表侧 `reports.py` risks 五项（`LOW_SCORE_LINE=60.0`、`INACTIVE_DAYS=14`、`DEVIATION_LINE=20.0`）；分组侧 `group_learning_analytics.py` learning_risk（<60% 高、<80% 中、否则稳）；两套并存不改口径（主控 2026-12-01 裁定） | 无（未对仪表盘断言） | 需新建（测试） |

### SC-35-3 权限现状（会话 vs 令牌）

| 维度 | 现状 | 证据 |
|---|---|---|
| 会话＋角色 | 已存在 | `dashboard/access.py::roles_required`（未登录 302、角色不符 403）；教师端全部 API 均加 `@roles_required("teacher","admin")`（`views/api.py` 全文件）；`tests_card_progress_permissions.py`（教师跨校 403、学生访问 302/403、匿名 302/403、CSV 范围与 JSON 一致） |
| 学生看自己 | 已存在（页面） | `pages.py::student_dashboard`（:158，只查本人学校＋姓名）；`common.py::_require_record_access`（:80） |
| 教师跨校 | 已存在 | `tests_card_progress_permissions.py::test_requesting_other_school_is_forbidden_on_every_entry`（三个入口全 403）；`progress.py::_visible_schools`（:25） |
| 令牌鉴权 | **缺失** | `DeviceToken`（SC-05，`accounts/models.py:66`：per-user＋device、只存 SHA-256 摘要、`revoked_at`）只在 `accounts/` 内被引用，全库他处 0 引用；无学生端 token-auth 数据端点。`analytics_source._authorized`（:28）是单一共享 `ANALYTICS_SOURCE_TOKEN`（全有或全无，无 per-scope）；`telemetry._client_token_ok` 同为单一共享 `TELEMETRY_API_TOKEN`。SC-05 #1 已证明"A 令牌＋body 写 B → 归属 A"（receiver 侧，12 项 E2E），但那是提交归属、不是仪表盘读取鉴权 |

### SC-35-2 性能现状（为什么要先测再定优化）

教师仪表盘一次加载的调用链（`pages.py::teacher_analytics` :242）：

1. `build_analytics()`（`analytics.py:59`）：`list_latest_records()` 全量读 review DB 一次；
   随后作业/分组维度多处 Python 层循环（作业行逐个扫全量记录、分组行逐个扫全量记录）。
2. `build_group_learning_analytics()`（`group_learning_analytics.py:16`）：
   `build_personal_lineage()` 再算一遍个人谱系（目标/已识别/剩余/进度）。
3. 若再并入 `reports.build_reports()` 的 risks（SC-35-4 方案），则是**第三遍**全量读库＋聚合。

200 学生 × 20 作业 ≈ 4000 条最新记录（未计历史重试行）时，三遍全量 Python 聚合＋模板渲染
能否 ≤2 秒，未测未知。另注意计时口径未定：是服务端渲染总耗时、还是 API JSON 耗时、
含不含模板渲染、在 CI（windows-latest）测还是在生产（`127.0.0.1:18800`）测——须实现轮次定（见 §六）。

### 可复用的现有能力

| 能力 | 位置 | 复用点 |
|---|---|---|
| 仪表盘页面壳 | `pages.py::teacher_analytics`（:242）、`templates/dashboard/teacher_analytics.html` | 学校/作业/分组三维度＋学习组总览＋组内下钻，已有 KPI 卡（风险学生计数 `learning_groups.summary.at_risk`） |
| 仪表盘 JSON | `api.py::teacher_api_analytics`（:74） | `build_analytics`＋`learning_groups` 的 JSON 形态；SC-35-4 的 risks 可并入同一 payload |
| 教师总览 | `pages.py::teacher_dashboard`（:183）、`_teacher_overview_metrics`（:223） | 提交/学生/作业/通过/关注/均分六数 |
| 教学报表 | `pages.py::teacher_reports`（:481）、`api.py::teacher_api_reports`（:707）、`reports.py::build_reports`（:164） | 风险明细（risks＋detail）、导出（`export_workbook` :619）、`_report_scope`（`common.py:346`） |
| 错误看板模式 | `dashboard/error_dashboard.py`（:57）、`error_analytics.py` | SC-34 同款"教师/管理员只读 JSON＋角色＋窗口＋脱敏"端点模式；测试 18 例（`tests_error_dashboard.py`）可照抄结构 |
| 金标准测试模式 | `dashboard/tests_sc23_completion_rate.py`、`tests_sc23_active_students.py` | 固定数据集＋手算断言＋CI 收集（`ci.yml:59` `manage.py test dashboard` 全量收集，新测试文件自动进 CI，无需改 CI） |
| 令牌底座 | `accounts/models.py::DeviceToken`（:66）、`device_token_views.py`（签发/核验/撤销/统计） | SC-35-3 的 token→identity 解析底座；撤销后 401 已有（SC-05 #2 PASS） |
| 403 测试模式 | `dashboard/tests_card_progress_permissions.py` | "每个入口都测一遍 403"的写法（`_urls()` 遍历＋三类主体：越权教师/学生/匿名）可直接照抄 |

## 三、文件清单

路径前缀：后端 `源码工作区/v0714-independent-20261024/02_后端/homework_web/`。**红级文件只列 REQ，不落盘、不改。**

### 新建

| 文件 | 内容 |
|---|---|
| `02_后端/homework_web/dashboard/tests_learning_dashboard.py`（暂定名） | SC-35-1 金标准测试：固定数据集（沿用 SC-23 金标准数据＋扩展到 6 区块）→ 对 `build_analytics` / `build_reports` / `build_group_learning_analytics` 每个指标断言手算值；正确率指标断言"返回 None/未设置"（见 §八） |
| `02_后端/homework_web/dashboard/tests_learning_dashboard_perf.py`（暂定名） | SC-35-2 性能测试：合成 200 学生 × 20 作业数据集生成器（fixture/工厂函数）＋计时断言（教师仪表盘加载 ≤2 秒，计时口径见 §六决策 2）；超时时输出各段耗时分解（读库/聚合/渲染）以便定位 |
| `02_后端/homework_web/dashboard/learning_dashboard_views.py`（暂定名）或并入既有 `views/api.py` | SC-35-3 学生令牌数据端点：`GET /api/student/learning-dashboard`（暂定名，以 REQ 落点为准），DeviceToken 鉴权 → token.user → 只返回本人数据；请求他人数据 → 403；撤销令牌 → 401；无令牌 → 401 |
| `02_后端/homework_web/dashboard/tests_student_token_scope.py`（暂定名） | SC-35-3 测试：A 令牌取 A 数据 200、A 令牌取 B 数据 403、撤销后 401、无令牌 401、过期/伪造令牌 401；照 `tests_card_progress_permissions.py` 的"每个入口都测"写法 |
| `02_后端/homework_web/dashboard/tests_learning_dashboard_risks.py`（可并入 `tests_learning_dashboard.py`） | SC-35-4 测试：仪表盘 payload 含 risks、每人含 `detail`（列入原因）、五项规则各至少一个正例＋一个反例 |
| `docs/evidence/SC-35/scope-plan-20261201.md` | 本方案（已落盘） |

### 改动

| 文件 | 改动内容 | 备注 |
|---|---|---|
| `02_后端/homework_web/dashboard/analytics.py` | SC-35-4：`build_analytics` 返回值加 `risks` 键（复用 `reports.py` 的 risks 构造，抽成共用函数，避免两处各算一遍——否则教师仪表盘一次加载变成三遍全量读库，恶化 SC-35-2） | 纯函数改动，可单测；注意 `reports.py` 与 `analytics.py` 的目标名单口径须一致（都走 `selectors`/`audience`，SC-23 已收口） |
| `02_后端/homework_web/dashboard/views/api.py` | SC-35-4：`teacher_api_analytics`（:74）payload 并入 risks（若 `build_analytics` 已加，则此处零改动）；SC-35-3 若新端点挂本文件，加视图函数 | 新端点建议独立视图文件，保持 `api.py` 不膨胀；挂哪由主控定 |
| `02_后端/homework_web/templates/dashboard/teacher_analytics.html` | SC-35-4：风险区块加"列入原因"列（取 risks 中每人的 `detail`）；学习组下钻行 `learning_risk` 标签旁加原因（复用 `teacher_reports.html:167-193` 的 risks 渲染结构） | 模板改动，需教师浏览器 GUI 核对（见 §八） |
| `02_后端/homework_web/dashboard/reports.py` | SC-35-4 若抽 risks 为共用函数：把 risks 构造抽成 `build_risks(students, per_student, ...)` 供 `analytics.py` 复用；`build_reports` 改调共用函数，返回值不变 | 重构须保持 `teacher_reports` 输出不变，回归用既有报表测试覆盖 |
| `02_后端/homework_web/dashboard/group_learning_analytics.py` | SC-35-2 若性能不达标：优化点候选（见 §六决策 3），如 `learning_risk` 计算复用已算好的聚合、避免重复扫全量记录 | 先测再改，不预设优化 |
| `02_后端/homework_web/accounts/device_token_views.py` | SC-35-3：若学生端点直接复用 `verify_device_token` 的核验逻辑，抽共用函数；不改签发/撤销行为 | 只做加法，不动 SC-05 已 PASS 的行为（SC-05 #1/#2/#3） |
| `02_后端/docs/metrics.md` | 不改（六指标已定稿）。若 SC-35-1 验证中发现口径与实现分歧，追加变更记录（由指标维护人确认） | 只定口径、不改实现 |

### 红级文件（只列 REQ，不落盘）

| 文件 | REQ | 说明 |
|---|---|---|
| `02_后端/homework_web/dashboard/urls.py` | REQ-SC35-ROUTE | 新增学生令牌数据端点路由（`GET /api/student/learning-dashboard` 暂定名）；若仪表盘只改既有 `teacher/api/analytics` 既有路由，则该部分无需 REQ。红级禁改，由主控统一落 |
| `02_后端/homework_web/homework_web/settings.py` | — | 本卡无 settings 改动需求（性能阈值 2 秒放测试断言，不进 settings；令牌复用 SC-05 既有 env） |
| `.github/workflows/ci.yml` | — | 无需改：`ci.yml:59` 已全量收集 `manage.py test dashboard`，新测试文件自动进 CI；但 remote Actions 未跑过（SC-23 #2 BLOCKED 同款缺口），性能测试在 CI 计时口径须另定（见 §六决策 2） |

## 四、测试清单（每条验收 → 测试 → 命令）

测试基线命令（MING，`02_后端/homework_web` 目录，`.venv-studycheck` Python）：

```powershell
$env:DJANGO_DEBUG="true"
..\..\.venv-studycheck\Scripts\python.exe manage.py test dashboard.tests_learning_dashboard dashboard.tests_student_token_scope -v 1
```

全量回归：`python manage.py test dashboard`（CI 同款，`ci.yml:59-62`）。

| 验收条 | 测试 | 命令/断言 |
|---|---|---|
| SC-35-1 | 金标准测试：固定数据集（3 学生含 1 停用、2 份作业，沿用 SC-23 金标准数据并扩展到 200×20 性能集之外的 6 区块）；对完成率/按时率/有效时长/剩余/风险逐指标手算断言；正确率断言"未设置"（None，不展示）；分母 0 → None；停用账号不进分母 | 后端：`dashboard.tests_learning_dashboard::test_golden_*`；手算值写进测试注释或对照表（沿用 SC-33 `test_timer_decision_sc33.py` 的"8 序列断言＋手算值"模式） |
| SC-35-2 | 性能测试：合成 200 学生 × 20 作业数据集（生成器放测试文件内，可复现、固定种子）；计时教师仪表盘加载（口径见 §六决策 2），断言 ≤2 秒；附各段耗时分解输出；CI 环境与本地计时分开记录（CI 计时仅作参考，不作 PASS 唯一依据） | 后端：`dashboard.tests_learning_dashboard_perf::test_200x20_under_2s`；本地实跑命令同基线命令；若超时，测试输出分解后按 §六决策 3 优化再测 |
| SC-35-3 | 令牌隔离测试：A 令牌取 A 数据 200 且只含 A 的行；A 令牌取 B 数据 403；撤销后 A 令牌 401；无令牌 401；伪造令牌 401；学生会话取教师端 302/403（既有 `tests_card_progress_permissions` 覆盖，不重复） | 后端：`dashboard.tests_student_token_scope::test_*`；写法照 `tests_card_progress_permissions.py`（每个入口×每类主体） |
| SC-35-4 | 风险原因测试：构造含五项规则正例的数据集（未提交/连续低分/长期不活跃/被退回/评分背离各至少 1 人），断言仪表盘 payload 的 risks 每人含非空 `detail` 且与规则一致；模板测试断言风险区块渲染出原因列；反例：不符合规则者不在列表中 | 后端：`test_risks_have_reasons`（API 层）＋ `test_risks_page_renders_reasons`（模板层）；规则阈值取 `reports.py` 常量（60.0/14 天/20.0），不另写 |
| 回归 | 现有完成率/报表/错误看板/权限测试全绿 | `manage.py test dashboard.tests_sc23_completion_rate dashboard.tests_error_dashboard dashboard.tests_card_progress_permissions dashboard.tests_teacher_api`（以实际模块名为准） |

## 五、REQ 清单（实现轮次由主控裁决，本方案只列不落盘）

| REQ | 内容 | 前置 |
|---|---|---|
| REQ-SC35-ROUTE | 在 `dashboard/urls.py`（红级）落学生令牌数据端点路由（暂定 `GET /api/student/learning-dashboard`） | 视图＋测试先行通过（沿用 REQ-GATE33 模式：视图已实现并测试通过，主控只落路由；测试用临时 urlconf 验同一路由形态） |
| REQ-SC35-PERF | 200×20 计时口径裁决（见 §六决策 2）：测服务端渲染总耗时还是 API JSON 耗时、在哪测、CI 计时算不算 | 性能测试开工前须定，否则"≤2 秒"无靶子 |

## 六、开放决策（实现前必须拍板，否则部分条目无法开工）

1. **六区块的仪表盘形态**：SC-35 的"学生/教师学习仪表盘"是指既有 `teacher_analytics`（教师）＋ `student_dashboard`（学生）两个页面分别补齐六区块，还是新建统一仪表盘页？建议前者（复用壳），但须主控确认，否则 SC-35-1 的"每个指标"落点不明。
2. **SC-35-2 计时口径**：测什么（服务端渲染总耗时 / `teacher_api_analytics` JSON 耗时 / 浏览器端到端）、在哪测（MING 本地类生产库 / CI windows-latest / 测试服）、数据集是合成还是真实脱敏数据、2 秒是否含模板渲染。建议：服务端 `teacher_api_analytics` JSON 耗时（不含模板）为主断言，页面全加载耗时为参考值；合成数据固定种子可复现。
3. **SC-35-2 优化策略**：若实测超 2 秒，优化顺序：① risks 与 analytics 共用一次聚合（避免三遍读库）；② `list_latest_records` 后 Python 层循环改 SQL 聚合或预索引；③ 分页/懒加载（仪表盘默认只算总览，明细按需取）。先测再改，不预设优化、不提前重构。
4. **SC-35-3 端点形态**：学生令牌端点是全新 `GET /api/student/learning-dashboard`，还是给既有学生端接口加 DeviceToken 鉴权？建议全新只读端点（只做加法，不动既有会话端点）；令牌解析复用 `verify_device_token` 的核验逻辑抽共用函数。
5. **SC-35-4 风险口径**：仪表盘显示报表侧 risks 五项（带 detail），还是分组侧 learning_risk 三档（高/中/稳，无 detail）？建议：仪表盘风险列表用报表侧五项（自带原因），学习组总览保留 learning_risk 计数；两套并存不改口径（主控 2026-12-01 已裁定）。

## 七、工作量：中

- SC-35-1：金标准测试（小–中；口径已定稿，只需写数据集＋断言；正确率除外）。
- SC-35-4：risks 接入仪表盘（小；计算已存在，抽共用函数＋模板一列＋测试）。
- SC-35-3：令牌端点（中；新鉴权＋scope 比对＋测试；底座 SC-05 已在）。
- SC-35-2：性能测试（小）＋可能的优化（中–大，取决于实测结果；先测再定）。
- 合计中；是三张卡中唯一"先做测试就能先拿到部分 PASS"的一张。

## 八、即使做了也暂时无法 PASS 的条目及原因

| 条目 | 原因 |
|---|---|
| SC-35-1（正确率） | 逐题判分无落库，正确率无数据可验。能做的只是断言"返回 None/未设置、不展示"（metrics.md §4 已明言本期不展示）。要真验正确率数值，须先实现逐题判分落库（SC-31 备注：若未来实现逐题判分，须复用 metrics.md 口径）——那是另一张卡的工作量。 |
| SC-35-1（冯思语复算） | SC-31 #7 同款依赖：金标准复算须冯思语真人逐个复算并留对比表（PDF 审计口径记 N/A）。实现方自算不能替代复核人复算。 |
| SC-35-2（CI 计时） | remote Actions 未跑过（SC-23 #2 BLOCKED 同款缺口）；CI（windows-latest）计时与生产计时口径不同，CI 数字只能参考。生产/类生产环境计时须另行安排（测试服或 MING 类生产库）。 |
| SC-35-3（真机令牌） | 单测可用签发令牌验 403；但"A 令牌"真实场景是学生设备上的令牌，需真实设备令牌双账号验证（A/B 各一台设备或两个令牌），单测不能替代。 |
| SC-35-4（教师 GUI） | API＋模板测试可验原因列存在；教师浏览器上真实看到"为什么被列入"，需教师端 GUI 走通（同 SC-34 #5 的 GUI 缺口）。 |

## 九、实现顺序建议

**三张卡中先做 SC-35**。理由：壳与数据层大半在位、决策最少、可先行项最多。
建议卡内顺序：① SC-35-4（风险接入仪表盘，最小改动、最快见效）→ ② SC-35-1（金标准测试，口径已定稿）→
③ SC-35-3（令牌端点，需 REQ 落路由）→ ④ SC-35-2（性能测试先行，优化按实测结果定）。
做完 SC-35 后，SC-32 获得宿主仪表盘，SC-14 获得事件通道复用对象（仪表盘消费学习事件统计）。
