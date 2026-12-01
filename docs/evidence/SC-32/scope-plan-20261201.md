# SC-32 信任分 v1 与教师综合评价 · 可行性评估与实现方案

> 评估日期：2026-12-01｜分支：`release/0.13.0`｜HEAD：`b423cca`
> 工作根：`源码工作区\v0714-independent-20261024`
> 性质：**只评估出方案，不写实现代码**。本文件为方案文档，不新建 `plans/SC-32-verify.md`（实现轮次再建）。
> 口径来源：验收原文取自 `文件库/板块交付/20261130_汇总/_分人验收/04_黄恩琪.md:116-124`
> （逐卡表，证据来源注为 PDF 任务书切片 `sc_split/04_黄恩琪.md`；任务书 2026-11-21 PDF 第六部分原文）。
> 2026-11-21 PDF 原件未在 git 跟踪文件内找到（`git ls-files` 全量 2794 文件无此 PDF），
> 故以分人验收逐卡表引用的原文为准；若实现轮次拿到 PDF 原件，需逐字复核一次。
> 摘要对照：`docs/evidence/PDF_COVERAGE_20261201.json` SC-32（3 条 NOT RUN，本期不做）。

## 一、验收原文（逐条）

| # | 验收标准（原文） |
|---|---|
| SC-32-1 | 5 个构造学生（正常、挂机、整段粘贴、AI 未申报、口试不合格）的信任分排序符合预期 |
| SC-32-2 | 分项依据可点开查看（每项显示计算依据） |
| SC-32-3 | 冻结后修改需要填写原因并留痕 |

补充口径（分人验收同节小结，源自任务书）：五项权重、0–100 打分、<60 进「待人工复核」。
**注意**：五项权重的具体数值、每项扣分规则、5 个构造学生的"预期"排序/分值，
在已见材料（分人验收、分工总表、metrics.md）中均未写明，须任务方/主控拍板（见 §六）。
依赖关系（`00_分工总表_20261125.md:103`）：**SC-32 依赖 SC-35 仪表盘**。

## 二、现状映射表

总体结论：**零实现，且是三张卡中前置决策最多、信号源缺口最大的一张**。
全库 grep「信任分 / trust_score / trustScore」0 命中；五项权重、0–100 打分、
<60 进「待人工复核」均无实现；无页面、无接口、无模板。
`frozen` 只命中 `@dataclass(frozen=True)`（`dashboard/review_repository.py:81/:94/:119/:494` 等），
那是不可变数据类、不是"确认后冻结"流程；另 `timer_store.py` 的 `frozen=True` 同理。
即 SC-32-3 的冻结状态机完全不存在。

| 验收条 | 判定 | 现状证据（已读代码，行号为当前分支实测） |
|---|---|---|
| SC-32-1 信任分排序 | 需新建（定义＋计算＋信号） | 计算层零实现。信号源 5 项中只有 1 项有数据源（见下表）；权重/公式/预期排序均未定。 |
| SC-32-2 分项依据可点开 | 需新建（视图＋钻取） | 钻取模式已在（见复用表）：`TeacherFeedback.rubric_scores` 分项得分 JSON、`reports.py` 评分偏差明细、`error_dashboard` 样本脱敏展示。但信任分分项本身不存在，无物可钻取。 |
| SC-32-3 冻结后修改留痕 | 需新建（状态机＋审计） | 冻结流程不存在。留痕模式已在：`sc33_config.sc33_params`（POST 改参数写审计）、`timer_store.update_decision_params`（:1105，参数变更审计）、`telemetry.models.FeedbackStatusLog`（状态流转留痕）、`TeacherFeedback.override_reason`（覆盖理由字段）。 |

### SC-32-1 五个构造学生的信号源摸底（逐项）

| 构造学生 | 含义（按验收字面） | 信号源现状 | 判定 |
|---|---|---|---|
| 正常 | 基线，无异常行为 | 完成率/按时率/有效时长均有口径（`metrics.md` §1–§3）与实现（`selectors.py`、`on_time_readonly.py`、`timer_store.py`） | 已存在（基线） |
| 挂机 | 长时间无交互却累计时长 | **有**：SC-33 心跳判定（`timer_store.py::apply_heartbeat` :377、`evaluate_effective_seconds` :925；空档 >30.0 秒不计；最近 120 秒无交互不算有效；`learning_heartbeats.accepted=1` 才计） | 已存在（可复用） |
| 整段粘贴 | 作答内容整段粘贴 | **无**：全库 grep paste/clipboard 0 命中；前端无粘贴事件采集；无粘贴检测字段 | 需新建（采集口＋判定） |
| AI 未申报 | 用了 AI 但未申报 | **无**：全库无 AI 申报字段/流程（`declar`/`ai_usage` 0 命中）；作答流程无"是否使用 AI"申报项 | 需新建（申报字段＋比对） |
| 口试不合格 | 口试环节未通过 | **无**：全库无口试字段/流程（`oral`/口试 0 命中）；`TeacherFeedback` 只有 decision（通过/退回/仅备注）＋教师分，无口试结论 | 需新建（口试结果字段＋流程） |

即：5 项信号中 3 项（粘贴、AI 申报、口试）连数据从哪来都没定——
这不是"计算函数没写"，而是"采集口＋教学流程＋字段"三层都缺。
实现 SC-32-1 必须先有这三项的采集方案，否则信任分只能算出 2 项（正常＋挂机），
5 人排序无法"符合预期"。

### 可复用的现有能力（实现时直接用，不要另建一套）

| 能力 | 位置 | 复用点 |
|---|---|---|
| 有效时长/挂机判定 | `receiver/timer_store.py`、`dashboard/on_time_readonly.py` | 挂机信号唯一来源；`effective_watch_ratio`、`max_position_ratio` 阈值（0.85/0.90）已定稿（`metrics.md` §2） |
| 完成率/排名/花名册 | `dashboard/selectors.py`（`active_students` :44、`completion_rate` :68、`build_roster` :237、`day_aggregates` :184 含排名） | 信任分计算的输入口径（分母＝在册学生、停用不进分母、分母 0 返回 None）与排序展示模式 |
| 评分偏差明细 | `dashboard/reports.py`（`deviations` 自查 vs 教师分偏差，`DEVIATION_LINE=20.0`） | "分项依据"的明细展示模式：每项带数值、阈值、方向 |
| 分项得分结构 | `dashboard/models.py::TeacherFeedback.rubric_scores`（:228，`[{name, score, max_score}]`，后端汇总、不信任前端总分） | 信任分分项的数据结构范式：分项 JSON＋后端计算 |
| 覆盖理由字段 | `dashboard/models.py::TeacherFeedback.override_reason`（:223） | "修改填原因"的字段范式 |
| 参数变更审计 | `dashboard/sc33_config.py::sc33_params`（:111）＋`timer_store.py::update_decision_params`（:1105） | SC-32-3 冻结后修改留痕的审计模式：改前值/改后值/操作人/时间/原因 |
| 状态流转留痕 | `telemetry/models.py::FeedbackStatusLog`、`feedback_views.transition_status` | 状态机＋流转日志的表结构范式 |
| 教师综合评价视图骨架 | `dashboard/views/pages.py::teacher_grading`（:491，批量评分看板）、`teacher_reports`（:481） | 教师侧列表＋详情的页面骨架；信任分视图可挂在同一导航下 |
| 仪表盘宿主 | `dashboard/views/pages.py::teacher_analytics`（:242）、`teacher_api_analytics`（`api.py:74`） | SC-32 依赖 SC-35：信任分展示位应落在仪表盘内，而不是另起一个孤立页面（见 §六决策 4） |

## 三、文件清单

路径前缀：后端 `源码工作区/v0714-independent-20261024/02_后端/homework_web/`，
前端 `源码工作区/v0714-independent-20261024/03_前端/`。**红级文件只列 REQ，不落盘、不改。**

### 新建

| 文件 | 内容 |
|---|---|
| `02_后端/homework_web/dashboard/trust_score.py`（暂定名） | 信任分计算纯函数：输入五项信号 → 0–100 分＋分项明细（每项：权重、原始值、扣分、计算依据文本/证据链接）；分母/阈值全部取自 `metrics.md`，不得自造口径；分项明细结构照 `TeacherFeedback.rubric_scores` 范式 |
| `02_后端/homework_web/dashboard/trust_score_views.py`（暂定名） | 教师端视图：信任分列表（排序）＋单学生分项钻取（点开看每项依据）＋冻结/解冻＋冻结后修改（必填原因）＋<60「待人工复核」队列；`roles_required("teacher","admin")` |
| `02_后端/homework_web/dashboard/models_trust.py` 或并入 `dashboard/models.py` 的新模型（由主控定落点） | `TrustScore`（学生＋作业/周期＋总分＋分项 JSON＋冻结标志＋冻结人/时间）＋ `TrustScoreAudit`（修改留痕：改前/改后/原因/操作人/时间）；只存身份键（学校＋姓名）与分值，不存作答正文 |
| `02_后端/homework_web/dashboard/tests_trust_score.py` | 计算层单测（5 构造学生排序断言）＋视图测试（钻取/冻结/留痕/权限） |
| `02_后端/docs/trust-score.md`（暂定名） | 信任分定义文档：五项权重、扣分规则、<60 复核流程、冻结规则（与 `metrics.md` 互引，不重复定口径） |
| `03_前端/...`（采集口，文件待定） | 粘贴事件采集、AI 申报勾选项、口试结果录入：三处采集口的文件清单待 §六决策 1–3 拍板后补（前端文件名、事件名、字段名均未定） |
| `docs/evidence/SC-32/scope-plan-20261201.md` | 本方案（已落盘） |

### 改动

| 文件 | 改动内容 | 备注 |
|---|---|---|
| `02_后端/homework_web/dashboard/models.py` | 若 `TrustScore` 并入本文件，加模型；若独立文件，则不改 | 二选一，由主控定；迁移由主控执行 `makemigrations` |
| `02_后端/docs/metrics.md` | 追加信任分指标定义（名称/公式/分母/窗口/数据来源/所在页面/负责人，8 字段齐，沿用 SC-31 格式）；权重与阈值变更走文末变更记录 | 只定口径、不改实现；由指标维护人黄恩琪确认 |
| `02_后端/homework_web/dashboard/views/pages.py` 或 `api.py` | 信任分视图若挂在既有 `teacher_analytics`/`teacher_api_analytics` 内，需在 `teacher_analytics` 上下文或 `teacher_api_analytics` payload 里加 `trust_scores` 键 | 若独立新页面/新端点，则不改这两个函数，另起视图文件 |
| `02_后端/homework_web/templates/dashboard/teacher_analytics.html` | 加信任分区块（列表＋点开钻取）或加入口链接到独立信任分页 | 模板改动，随视图方案定 |
| `03_前端/...`（作答页） | 加 AI 申报勾选（提交时必填或选填，待决策）＋粘贴事件上报 | 待 §六决策 1–2 |

### 红级文件（只列 REQ，不落盘）

| 文件 | REQ | 说明 |
|---|---|---|
| `02_后端/homework_web/dashboard/urls.py` | REQ-SC32-ROUTE | 新增信任分列表/钻取/冻结/修改路由。红级禁改，由主控统一落 |
| `02_后端/homework_web/homework_web/settings.py` | REQ-SC32-CONFIG | 若信任分阈值（<60 复核线）或权重需进 settings/env 才走 REQ；优先放 `TrustScore` 配置表或沿用 SC-33 参数模式（`sc33_params` 式后台可配＋审计），避免动 settings |
| `02_后端/homework_web/accounts/urls.py`（根 urlconf） | — | 仅当新增 app/前缀挂载时才需 REQ；优先复用 `dashboard/` 前缀，避免动根 urlconf |

## 四、测试清单（每条验收 → 测试 → 命令）

测试基线命令（MING，`02_后端/homework_web` 目录，`.venv-studycheck` Python）：

```powershell
$env:DJANGO_DEBUG="true"
..\..\.venv-studycheck\Scripts\python.exe manage.py test dashboard.tests_trust_score -v 1
```

全量回归：`python manage.py test dashboard`（CI 同款，`ci.yml:59-62`）。

| 验收条 | 测试 | 命令/断言 |
|---|---|---|
| SC-32-1 | 构造 5 学生固定数据集（正常、挂机、整段粘贴、AI 未申报、口试不合格各 1 人，每人五项信号值写死），调计算纯函数，断言总分排序＝任务方书面确认的预期顺序（预期顺序本身须先以文档形式固定，见 §八）；另断言每人总分在 0–100 内、<60 者进复核队列 | 后端：`dashboard.tests_trust_score::test_five_students_ranking`；构造数据以 fixture/工厂函数写进测试文件，不依赖真实学生数据 |
| SC-32-2 | 钻取测试：取任一学生信任分，断言返回的分项数组每项含 `name`/`weight`/`value`/`deduction`/`evidence`（依据文本或证据链接）；页面测试断言分项可点开（模板含钻取元素且数据齐全）；依据中的数值与输入信号逐项可复算 | 后端：`test_breakdown_evidence`（API 层）＋ `test_breakdown_page_renders`（模板层）；复算：用同一固定数据集手算分项值断言 |
| SC-32-3 | 冻结测试：冻结后不带原因修改 → 400 且分值不变；带原因修改 → 200 且审计表多一条（改前/改后/原因/操作人/时间齐全）；未冻结时修改不强制原因；非教师角色冻结/修改 → 403；审计列表可查 | 后端：`test_frozen_edit_requires_reason`、`test_frozen_edit_audit_trail`、`test_frozen_permissions`；审计断言照 `sc33_params` 审计模式 |
| 回归 | 现有 SC-33/SC-34/完成率测试全绿 | `manage.py test dashboard.tests_sc33_config dashboard.tests_error_dashboard dashboard.tests_sc23_completion_rate` |

## 五、REQ 清单（实现轮次由主控裁决，本方案只列不落盘）

| REQ | 内容 | 前置 |
|---|---|---|
| REQ-SC32-ROUTE | 在 `dashboard/urls.py`（红级）落信任分列表/钻取/冻结/修改路由 | 视图＋测试先行通过（沿用 REQ-GATE33 模式） |
| REQ-SC32-DESIGN | 五项权重与扣分规则、5 人预期排序、<60 复核流程、冻结规则（见 §六决策 1–4），须主控/任务方拍板 | 无此拍板无法开工（不是技术问题，是定义缺失） |
| REQ-SC32-CONFIG | 权重/阈值放哪（代码常量 vs 后台可配＋审计）：建议照 SC-33 模式后台可配＋审计，避免动 settings.py 红级；若坚持进 settings 才走本 REQ | 与 REQ-SC32-DESIGN 一并定 |

## 六、开放决策（实现前必须拍板，否则无法开工）

1. **五项权重与扣分规则**：五项各占多少权重、每项什么行为扣多少分、0–100 如何合成。分人验收只说"五项权重"存在过、未给数值；`metrics.md` 无信任分定义。须任务方书面给表。
2. **粘贴信号采集口**：前端作答页是否监听粘贴事件（粘贴内容长度/次数阈值？整段粘贴如何界定——一次粘贴超 N 字？）、事件经什么通道上报（telemetry 事件扩展？学习事件 SC-14 通道？）、隐私边界（粘贴内容本身禁上报，只报"发生了粘贴＋长度区间"）。
3. **AI 申报机制**：作答提交时是否设"是否使用 AI"申报项（必填/选填）、未申报如何发现（教师判定？文本特征？申报与检测不一致如何处理）、申报字段落哪张表。
4. **口试环节**：口试是什么流程（线上/线下？谁录入结果？）、口试不合格字段落哪（`TeacherFeedback` 扩展 decision？还是独立口试记录？）、口试与信任分的关系（口试不合格扣多少分、还是直接进复核）。
5. **5 人"预期"排序**：SC-32-1 的"符合预期"须先把预期写成文档（5 人顺序＋每人期望分值区间），否则测试无法断言。预期由任务方（黄恩琪/主控）书面确认。
6. **宿主位置**：信任分视图挂在 SC-35 仪表盘内（依赖关系要求）还是独立页面？建议挂仪表盘（`teacher_analytics` 上下文＋`teacher_api_analytics` payload），避免另起孤立页面。
7. **冻结粒度**：按学生冻结、按作业冻结、还是按批次冻结？冻结后谁可解冻？冻结是否影响学生端展示？

## 七、工作量：大

- 定义层：权重表＋扣分规则＋预期排序＋复核/冻结流程（文档＋拍板，工作量不在代码内，但阻塞开工）。
- 采集层：三个新采集口（粘贴/AI 申报/口试），涉及前端事件＋后端字段＋流程，约等于三个小功能。
- 计算＋展示层：信任分纯函数＋列表/钻取视图＋冻结状态机＋审计＋测试，约 1 个完整功能模块。
- 三张卡中工作量最大、前置决策最多。

## 八、即使做了也暂时无法 PASS 的条目及原因

| 条目 | 原因 |
|---|---|
| SC-32-1（排序） | 计算层可用构造数据验排序；但"符合预期"的前提是预期本身书面化（§六决策 5）。无预期文档，测试断言无靶子，无法判 PASS。另：粘贴/AI 申报/口试三项信号无真实数据源，构造数据只能验计算、不能验"真实学生行为被正确打分"。 |
| SC-32-2（分项依据） | 钻取展示可用构造数据验；但"每项显示计算依据"中的依据若指向真实事件（粘贴记录/心跳序列/申报记录），需真实采集链路跑通才能验真。 |
| SC-32-3（冻结留痕） | 状态机＋审计可用单测验；但冻结是教师管理动作，需教师真人操作（冻结→改→查审计）验证，单测不能替代。 |
| 全卡 | 依赖 SC-35 仪表盘（分工总表:103）：若信任分挂仪表盘，SC-35 未落地则 SC-32 无宿主；若独立页面，则须另行拍板（§六决策 6）。另：权重/扣分规则若在实现后改口径，测试与预期文档须同步改。 |

## 九、实现顺序建议

在三张卡中排最后。先做 SC-35（给信任分提供宿主仪表盘），再做 SC-14（给信任分提供事件源：粘贴事件可复用学习事件通道），
SC-32 最后——且开工前置是 §六决策 1–5 全部拍板（权重表、三个采集口、预期排序文档）。
若决策迟迟不定，SC-32 可先只做"计算纯函数＋构造数据排序单测"的最小闭环，但仍判 NOT RUN（无预期靶子）。
