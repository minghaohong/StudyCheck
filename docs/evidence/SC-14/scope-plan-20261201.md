# SC-14 学习记录器（事件流＋过程 MD 上云）· 可行性评估与实现方案

> 评估日期：2026-12-01｜分支：`release/0.13.0`｜HEAD：`b423cca`
> 工作根：`源码工作区\v0714-independent-20261024`
> 性质：**只评估出方案，不写实现代码**。本文件为方案文档，不新建 `plans/SC-14-verify.md`（实现轮次再建）。
> 口径来源：验收原文取自 `文件库/板块交付/20261130_汇总/_分人验收/02_廖一涵.md:63-73`
> （逐卡表，证据来源注为 PDF 任务书切片；任务书 2026-11-21 PDF 第六部分原文）。
> 2026-11-21 PDF 原件未在 git 跟踪文件内找到（`git ls-files` 全量 2794 文件无此 PDF），
> 故以分人验收逐卡表引用的原文为准；若实现轮次拿到 PDF 原件，需逐字复核一次。
> 摘要对照：`docs/evidence/PDF_COVERAGE_20261201.json` SC-14（5 条 NOT RUN，本期不做）。

## 一、验收原文（逐条）

| # | 验收标准（原文） |
|---|---|
| SC-14-1 | 手动修改 jsonl 任意一行后，校验工具报告"第 N 行链断裂"。 |
| SC-14-2 | 生成的 MD 的统计值与原始事件计算结果一致（测试中用固定事件序列断言）。 |
| SC-14-3 | 教师端能下载某学生一周的过程 MD 压缩包。 |
| SC-14-4 | 每天事件文件不超过 2MB（高频事件合并或采样）。 |
| SC-14-5 | 隐私：不记录作答正文、不截屏、不记录按键内容，并写进用户说明。 |

前置依赖（`00_分工总表_20261125.md:101`）：**SC-14 依赖 SC-33 有效时长定稿**。
SC-33 现状：#1（8 种心跳序列与手算一致）PASS、#2（参数后台可配＋修改留痕）PASS、
#3（学生端与服务端一致 ≤5 秒）BLOCKED（需真机矩阵复核端到端）。
即有效时长判定口径已定稿（`metrics.md` §3、空档阈值 30.0 秒、服务端 `server_epoch` 基准），
但真实客户端心跳—落库—展示链路尚未闭合，SC-14 的事件口径须以 SC-33 定稿为准、不得另发明一套时长口径。

## 二、现状映射表

总体结论：**零实现，但复用底座最厚**。全库 `prev_hash` 0 命中、`study_recorder*` 0 命中、
无 `records/*.jsonl`、无校验工具、无"学习过程记录{日期}.md"生成器、无下载接口。

| 验收条 | 判定 | 现状证据（已读代码，行号为当前分支实测） |
|---|---|---|
| SC-14-1 链断裂校验 | 需新建 | 哈希链不存在。最接近的哈希模式只有 `telemetry/fingerprint.py::compute_fingerprint`（sha1，事件类型＋堆栈前 5 帧去行号），那是去重指纹、不是链式哈希。`ClientEvent` 模型（`telemetry/models.py`）无任何 hash/prev_hash 字段。 |
| SC-14-2 MD 统计一致 | 需新建 | MD 生成器不存在。最接近的 MD 能力是 `dashboard/md_library.py::validate_markdown`（作业 MD 校验）、`approve`/`publish`（:279/:302），对象是作业 MD，不是学习过程 MD；`today_board` 有 `pack.md`（今日作业包 MD），是另一类 MD。统计口径底座已在：`dashboard/selectors.py::completion_rate`（:68，唯一实现）、`metrics.md` §1–§6 六指标已定稿（SC-31 PASS 6/7）。 |
| SC-14-3 教师端周 MD zip 下载 | 需新建（端点＋打包） | 下载/打包模式已在：`telemetry/views.py::download_log_package`（:339，`FileResponse`＋仅 admin，教师 403）、`dashboard/reports.py::export_workbook`（:619，xlsx/CSV 导出）、`dashboard/views/exports.py::teacher_reminder_export`（:65，CSV 导出端点）。但"按学生按周取 MD 并打 zip"无实现。 |
| SC-14-4 单日 ≤2MB | 需新建（写入侧＋断言） | 无事件写入，故无合并/采样。最接近的容量控制：`telemetry/views.py::upload_log_package`（:292，日志包 ≤5MB，超限 413）、`telemetry_sink.py::enqueue`（pending 队列上限 `MAX_PENDING`，超限丢最旧）、`post_events` 批量 ≤50＋限流 30 条/小时/机（`telemetry/views.py:78-95`）。注意：30 条/小时的限流与"高频学习事件"直接冲突，学习事件不能照搬该限流（见 §五开放决策）。 |
| SC-14-5 隐私约束＋用户说明 | 需新建（约束＋文档） | "不记录"无实现可验（不是做了约束、而是没做功能）。隐私模式已在：`telemetry/models.py` 只存 `student_id` 不存姓名/学校（任务书 §四决策 1）；`error_dashboard.py` payload 白名单＋截断脱敏（不回传完整崩溃栈与学生姓名）；`telemetry_sink.py::redact()`（凭据/答案/隐藏评分块替换成占位符）。用户说明文档：全库 grep"用户说明/隐私"0 命中，无落点文档，需新建或由任务方指定落点。 |

### 可复用的现有能力（实现时直接用，不要另建一套）

| 能力 | 位置 | 复用点 |
|---|---|---|
| 事件上报端点 | `telemetry/views.py::post_events`（:128）、`telemetry/urls.py`（`api/telemetry/events/`） | Bearer 令牌（`TELEMETRY_API_TOKEN`，无令牌 401、未配置 503）、JSON 校验、批量 ≤50、幂等 `dedup_key`、原子拒绝、429 限流；契约见 `homework_web/docs/client_errors_api.md` |
| 事件存储模型 | `telemetry/models.py::ClientEvent` / `EventFingerprint` | `event_type` / `student_id` / `machine_id` / `assignment_id` / `app_version` / `payload` / `dedup_key` / `correlation_id` / `client_event_at` / `created_at`；指纹聚合 `EventFingerprint` |
| 客户端本地队列 | `03_前端/services/telemetry_sink.py` | 本地 pending 队列（`user_data/` 下）、批量切片、5 分钟定时 `flush()`、断网保留补传、`machine_id` 本地 uuid4 落盘、开关持久化、`redact()` 脱敏 |
| 心跳/有效时长 | `receiver/timer_store.py::apply_heartbeat`（:377）、`evaluate_effective_seconds`（:925） | SC-33 判定引擎：会话、心跳去重、空档 30.0 秒不计、服务端 `server_epoch` 基准、`accepted=1` 才计；学习事件类型须与该口径对齐 |
| 参数＋审计 | `dashboard/sc33_config.py::sc33_params`（:111）、`timer_store.py::update_decision_params`（:1105） | POST 改参数写审计、GET 读最后审计；SC-14 若有可配参数（采样率/合并窗口）照此模式 |
| 留痕模式 | `telemetry/models.py::FeedbackStatusLog` | 状态流转留痕表模式（校验/冻结类留痕可照抄结构） |
| MD 校验 | `dashboard/md_library.py::validate_markdown`（:106） | 生成的 MD 可复用同一校验入口做自检 |

## 三、文件清单

路径前缀：后端 `源码工作区/v0714-independent-20261024/02_后端/homework_web/`，
前端 `源码工作区/v0714-independent-20261024/03_前端/`。**红级文件只列 REQ，不落盘、不改。**

### 新建

| 文件 | 内容 |
|---|---|
| `03_前端/services/learning_recorder.py`（暂定名） | 学习事件类型定义＋客户端 jsonl 写入器：按日分文件 `records/{student_id}/{日期}.jsonl`、每行带 `prev_hash` 链式哈希（sha256 上一行 canonical JSON）、写前隐私过滤（禁作答正文/截屏/按键内容）、高频合并/采样、单日 2MB 封顶（超限停写＋记一条 `rollover` 事件） |
| `03_前端/services/learning_recorder_verify.py`（或 `tools/` 下 CLI） | 校验工具：逐行重算哈希链，断裂时报告"第 N 行链断裂"（行号＋期望/实际哈希前缀），退出码非 0 |
| `03_前端/tests/test_learning_recorder.py` | 固定事件序列单测：链完整通过、改任意一行报对应行号、2MB 封顶、隐私字段过滤 |
| `02_后端/homework_web/dashboard/learning_record.py`（暂定名） | 服务端 MD 生成器：读事件（jsonl 或入库事件）→ 按 `metrics.md` 口径算统计值 → 生成《学习过程记录{日期}.md》；统计函数必须是纯函数、可被固定事件序列单测直接调用 |
| `02_后端/homework_web/dashboard/learning_record_views.py`（暂定名） | 教师端视图：`GET /teacher/api/learning-records/<student>/week-pack`（暂定名，以 REQ 落点为准），按学生按周取 7 天 MD 打 zip 流式返回；`roles_required("teacher","admin")`；学生本人 403（同 SC-35-3 口径） |
| `02_后端/homework_web/dashboard/tests_learning_record.py` | 服务端测试：MD 统计值 vs 固定事件序列重算一致、周 zip 内容/文件名、权限四态、空周/缺失日行为 |
| `02_后端/docs/learning-record.md`（暂定名）或用户说明指定落点 | 事件类型表＋MD 格式＋隐私约束章节（SC-14-5 的文档落点，见 §五） |
| `docs/evidence/SC-14/scope-plan-20261201.md` | 本方案（已落盘） |

### 改动

| 文件 | 改动内容 | 备注 |
|---|---|---|
| `03_前端/services/telemetry_sink.py` | 学习事件复用 pending 队列＋flush 通道时，扩展 `EVENT_TYPES` 或新增独立 `report_learning_event()`；**不得**把学习事件塞进 `log/crash/video_error` 三类 | 若学习事件走独立 jsonl 上传通道，则不改本文件，改为新增上传调用点 |
| `02_后端/homework_web/telemetry/models.py` | 若学习事件入库复用 `ClientEvent`，扩展 `EventType`（新增 `learning_*` 类型）；若独立建表，则不改本文件、另建 `LearningEvent` 模型 | 二选一，实现轮次由主控拍板；独立建表更干净，但复用可少写接收/限流/去重 |
| `02_后端/homework_web/telemetry/views.py` | 若复用 `post_events`，放宽/分流学习事件的限流（30 条/小时/机不够高频事件用）；若独立端点，则不改本文件 | 限流值须与 SC-14-4 的合并/采样口径一起定（见 §五） |
| `02_后端/homework_web/docs/client_errors_api.md` | 追加学习事件上报契约章节（事件类型表、字段、限流、错误码） | 文档改动，非红级 |
| `02_后端/docs/metrics.md` | 若 MD 统计口径超出已有六指标，需追加变更记录（由指标维护人黄恩琪确认） | 只定口径、不改实现；变更走文末变更记录 |

### 红级文件（只列 REQ，不落盘）

| 文件 | REQ | 说明 |
|---|---|---|
| `02_后端/homework_web/dashboard/urls.py` | REQ-SC14-ROUTE | 新增教师端周 MD zip 下载路由（及学习事件上报路由，若新开端点）。红级禁改，由主控统一落 |
| `02_后端/homework_web/telemetry/urls.py` | REQ-SC14-ROUTE（同上，若动） | 若学习事件上报走 telemetry 前缀新路由，同样走 REQ |
| `02_后端/homework_web/homework_web/settings.py` | REQ-SC14-CONFIG | 新增存储目录/2MB 上限/采样率等配置项（如需进 settings）；`DJANGO_DEBUG` 等既有项不动 |
| `02_后端/homework_web/accounts/urls.py`（根 urlconf） | — | 仅当新增 app/前缀挂载时才需 REQ；优先复用现有 `telemetry/` 或 `dashboard/` 前缀，避免动根 urlconf |

迁移说明：若新增模型，迁移文件由主控在合并后执行 `makemigrations`（沿用 SC-34/ telemetry 合并模式），实现方不直接改 `migrations/`。

## 四、测试清单（每条验收 → 测试 → 命令）

测试基线命令（MING，`02_后端/homework_web` 目录，`.venv-studycheck` Python）：

```powershell
$env:DJANGO_DEBUG="true"
..\..\.venv-studycheck\Scripts\python.exe manage.py test dashboard.tests_learning_record -v 1
```

前端（`03_前端`）：`pytest tests/test_learning_recorder.py -v`（沿用 `tests/test_telemetry_sink.py` 的跑法）。
全量回归：`python manage.py test dashboard`（CI 同款，`ci.yml:59-62`）。

| 验收条 | 测试 | 命令/断言 |
|---|---|---|
| SC-14-1 | 校验工具单测：构造 10 行固定事件链，逐行改第 3/7/末行，断言报告"第 3/7/10 行链断裂"；未改动时退出 0；空文件/单行/截断文件行为有断言 | 前端 pytest：`tests/test_learning_recorder.py::test_verify_*`；另附 CLI 实跑：`python learning_recorder_verify.py records/<日期>.jsonl`（改前/改后各一次，留原始输出） |
| SC-14-2 | 固定事件序列单测：同一序列喂 MD 生成器与独立重算函数，断言 MD 内每个统计值（完成数/有效秒/事件数等）与重算一致；序列覆盖空事件、单日跨天、重复事件去重 | 后端：`dashboard.tests_learning_record::test_md_stats_match_events`；MD 内统计值须与 `metrics.md` 口径一致（完成率走 `selectors.completion_rate`，有效时长走 SC-33 判定） |
| SC-14-3 | 端点测试：教师登录取某学生一周 zip，断言 200、Content-Type 为 zip、包内 7 个 MD（缺失日按约定空文件或跳过并写清单）、文件名含学生标识与周起止；学生本人取他人包 403、未登录 302、教师取不存在学生 404 | 后端：`dashboard.tests_learning_record::test_week_pack_*`；路由挂载后用临时 urlconf 验同一路由形态（沿用 SC-34 `tests_error_dashboard` 模式） |
| SC-14-4 | 容量测试：高频事件模拟（构造 10 万条事件或按采样率折算），断言单日文件 ≤2MB；合并/采样逻辑单测：同一视频高频心跳合并后事件数下降且统计值不变（或按约定采样误差内）；超限停写不断链（下一日新文件链重新起头并注明） | 前端 pytest：`test_daily_file_size_cap`、`test_high_frequency_merge`；后端：服务端收到超限文件时 413（若走上传通道，沿用 `upload_log_package` 的 413 模式） |
| SC-14-5 | 隐私测试：事件 payload 含作答正文/截屏 base64/按键记录时，写入器丢弃或替换成占位符（断言落盘文件无原文）；`redact()` 覆盖新事件类型；用户说明含隐私章节（文档检查：grep 章节标题＋三项"不记录"逐条在场） | 前端 pytest：`test_privacy_fields_stripped`；文档核查：`grep -n "不记录作答正文\|不截屏\|不记录按键" <用户说明落点>` |
| 回归 | 现有 telemetry/SC-33/SC-34 测试全绿 | `manage.py test dashboard.tests_error_dashboard dashboard.tests_sc33_config telemetry`（以实际模块名为准） |

## 五、REQ 清单（实现轮次由主控裁决，本方案只列不落盘）

| REQ | 内容 | 前置 |
|---|---|---|
| REQ-SC14-ROUTE | 在 `dashboard/urls.py`（红级）落教师端周 MD zip 下载路由；若学习事件上报新开端点，一并落路由（或走 `telemetry/urls.py` 前缀） | 视图＋测试先行通过（沿用 REQ-GATE33 模式：视图已实现并测试通过，主控只落路由） |
| REQ-SC14-CONFIG | 存储目录（jsonl/MD 落盘位置）、单日 2MB 上限值、采样/合并参数、事件保留期等进 settings/env（settings.py 红级） | 参数默认值由实现方在方案里写明 |
| REQ-SC14-DESIGN | 事件类型清单＋jsonl 落点决策（见 §六开放决策 1–3），须主控/任务方拍板后才能开工 | SC-33 定稿已具备；缺三项决策 |

## 六、开放决策（实现前必须拍板，否则无法开工）

1. **jsonl 落点**：事件文件存客户端本地（`user_data/records/`，随日志包上传？）还是服务端实时入库（复用 `ClientEvent`）？验收说"每天事件文件"＋卡名"过程 MD 上云"，暗示事件在端、MD 上云，但未明说事件文件是否上云。两种落点决定 SC-14-1 校验工具跑在哪（客户端 CLI vs 服务端管理命令）与 SC-14-3 的数据源。
2. **事件类型清单**：哪些算学习事件（播放心跳/作答提交/视频切换/页面停留/粘贴？）。须与 SC-33 有效时长口径对齐，且与 SC-32 信任分信号（粘贴/AI 申报）共用同一事件源，避免两卡各采一套。
3. **限流与采样口径**：telemetry 现有限流 30 条/小时/机与高频学习事件冲突。学习事件限流值、合并窗口（例：同一视频 5 秒内多心跳合一条）、采样率，须与 SC-14-4 的 2MB 断言一起定。
4. **用户说明落点**：全库无"用户说明"文档。落点候选：`02_后端/docs/` 新增、或 `03_前端/05_文档/`、或仓库根 `docs/`；由任务方指定。
5. **MD 统计口径**：MD 内统计值与 `metrics.md` 六指标的对应关系（哪些指标进 MD、窗口按日还是按周汇总），由指标维护人确认。

## 七、工作量：大

- 前端：新写入器＋校验工具＋隐私过滤＋容量控制＋单测（约 1 个完整功能模块）。
- 后端：新 MD 生成器＋周 zip 下载端点＋测试（约 1 个完整功能模块）。
- 文档＋契约：事件类型表、MD 格式、隐私章节、client_errors_api.md 追加。
- 另有 3–5 项前置决策（§六），决策本身不在工作量内，但会阻塞开工。

## 八、即使做了也暂时无法 PASS 的条目及原因

| 条目 | 原因 |
|---|---|
| SC-14-1（真链路） | 校验工具本身可用构造文件验 PASS；但"真实客户端写出的 jsonl 被手改后报链断裂"需真实客户端跑出事件文件（L3 联调＋真机），单测不能替代。 |
| SC-14-4（真实高频） | 容量断言可用模拟事件验；但"高频事件合并或采样"在真实学习场景下的有效性（统计值不变形）需真实高频事件流（长时间观看/高频心跳）验证。 |
| SC-14-5（"不记录"的证明） | 写入器过滤可用单测验；但"确实没记"是否定命题，需代码审计＋真人复核用户说明，光靠测试不能闭合。 |
| SC-14-3（教师真下载） | 端点测试可验 zip 内容；教师浏览器 GUI 真下载＋打开核对，需教师端 GUI 走通（同 SC-34 #5 的 GUI 缺口）。 |
| 全卡 | 依赖 SC-33 #3（学生端与服务端一致 ≤5 秒）仍 BLOCKED；若 SC-33 真机链路复核改口径，SC-14 事件类型与 MD 统计须跟改。 |

## 九、实现顺序建议

在三张卡中排第二。先做 SC-35（壳已在、决策最少），SC-14 次之（底座厚、验收可自动化程度高），
SC-32 最后（信号源与权重决策未定）。SC-14 开工前置：§六决策 1–3 拍板（事件落点、类型清单、限流/采样）。
