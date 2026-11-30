contract_version: studycheck.client_event.v1

# 客户端事件回传契约（ClientEvent / LogPackage / FeedbackTicket）

> 方向：**客户端 → 服务端**，单向上报。服务端不回写业务结果到客户端。
> 本文是两套既有实现的**并集**契约：洪铭浩版（`telemetry/` app，已在 dev 分支落地）与廖一涵版（交接包内 2026-11-30 文档）。
> 并集不取替换：任一侧独有的字段都保留，见 §6「两版差异与裁决」。
> 用途：照本文即可写出能被现有 `telemetry/views.py` 接收的 mock，无需读源码。

---

## 1. 范围

| 项 | 内容 |
|---|---|
| 覆盖 | 事件上报（log / crash / video_error）、日志包上传下载、反馈工单 |
| 不覆盖 | 服务端聚合视图 H2/H3 的产出结构（见 `repair_queue.md`）、会话认证 |
| 时间基准 | 全部 ISO 8601 带时区；服务端存 UTC，展示层转本地 |

---

## 2. `ClientEvent` 字段表（两套并集，12 字段）

| 字段名 | 类型 | 必填 | 取值域 | 产出方 | 消费方 |
|---|---|---|---|---|---|
| `event_type` | string(16) | 是 | `log` / `crash` / `video_error`，封闭枚举 | 客户端 | 服务端存储、H2 聚合 |
| `student_id` | string(64) | 否 | 匿名学生标识；**允许空串**（崩溃时可能未登录） | 客户端 | H2/H3、K3、反馈工单 |
| `machine_id` | string(128) | 否 | 本地 `uuid4` 落盘的匿名机器 ID，非设备指纹 | 客户端 | 限流键、指纹聚合 |
| `assignment_id` | string(128) | 否 | 作业公开编号（`Assignment.assignment_id`），非数据库自增主键 | 客户端 | K3 三元定位、H2 |
| `app_version` | string(32) | 否 | 客户端版本串，如 `0.13.0` | 客户端 | H3 版本分布 |
| `payload` | object | 是 | 顶层必须是 JSON 对象；内部键按 `event_type` 见 §3；缺省 `{}` | 客户端 | 指纹计算、H2、人工复核 |
| `dedup_key` | string(128) | 否 | 客户端幂等键，全局唯一；**缺省时服务端生成 `gen-<uuid4hex>`** | 客户端 / 服务端 | 去重（唯一索引） |
| `correlation_id` | string(64) | 否 | `uuid4().hex`；串联事件与反馈工单 | 客户端 | M1a 工单、H2 归因 |
| `client_event_at` | string(ISO 8601) | 否 | 客户端本地发生时间，带时区；解析失败置 `null` | 客户端 | 时序分析、限速窗口 |
| `fingerprint` | string(40) | 否（服务端计算） | `sha1(事件类型 + 堆栈前 5 帧去行号)` 的 hex；无堆栈时退化为类型 + 错误摘要 | 服务端 | `EventFingerprint` 聚合、H2 |
| `created_at` | datetime | 否（服务端生成） | `auto_now_add`，UTC | 服务端 | 90 天保留期清理 |
| `id` | bigint | 否（服务端生成） | 自增主键；**不上报**，由清单 `sample_event_ids` 反向引用 | 服务端 | H2 抽样、人工复核 |

必填判据以服务端 `_parse_event()` 为准：只硬校验 `event_type` 与 `payload` 形状，其余字段缺失一律降级为空串，不整批报错。

---

## 3. `payload` 内部键（按 `event_type`）

| event_type | 键 | 类型 | 必填 | 取值域 / 说明 |
|---|---|---|---|---|
| `log` | `level` | string | 是 | `INFO` / `WARNING` / `ERROR` |
| `log` | `message` | string | 是 | 单行摘要，指纹退化时取前 200 字符 |
| `log` | `context` | object | 否 | 自由键值，不参与指纹 |
| `crash` | `app_version` | string | 是 | 与顶层 `app_version` 一致 |
| `crash` | `os` | string | 是 | 如 `Windows-11-10.0.22631` |
| `crash` | `traceback` | string | 是 | 完整标准堆栈文本；指纹取其中 `File "..."` 行前 5 帧 |
| `crash` | `recent_actions` | array<string> | 否 | 崩溃前最后若干操作，按时间正序 |
| `crash` | `stack` / `frames` | array | 否 | 结构化帧；元素为字符串或 `{file, function}`。优先级高于 `traceback` |
| `video_error` | `course` | string | 是 | 课程名，与工程内课程名一致 |
| `video_error` | `bvid` | string | 是 | `BV` + 10 位 |
| `video_error` | `p` | integer | 是 | 集号，**全链路统一用 `p`，不用 `episode`**；≥1 |
| `video_error` | `failure_reason` | string enum | 是 | `invalid_video_link` / `video_unavailable` / `non_video_direct_link` |

集号键名 `p` 是硬约定：客户端、H2 归纳维度、K3 补丁键、K6 下发键四者同名，改名即破坏三元定位。

---

## 4. `LogPackage`（日志包，zip）

| 字段名 | 类型 | 必填 | 取值域 | 产出方 | 消费方 |
|---|---|---|---|---|---|
| `package_id` | string(32) | 是 | `FB-<yyyyMMdd>-<0001 起四位序号>`，当天唯一 | 服务端 | 下载路径、工单引用 |
| `filename` | string(255) | 是 | 原始文件名，超出截断 | 客户端 | 人工排查 |
| `size_bytes` | integer | 是 | `1 ~ 5 242 880`（5 MB）；超限 413 | 服务端 | 存储核算 |
| `sha256` | string(64) | 是 | 上传流式计算，落库后不可改 | 服务端 | 完整性校验 |
| `storage_path` | string(512) | 是 | 服务端绝对路径，形如 `<TELEMETRY_LOG_PACKAGES_DIR>/FB-20261130-0001.zip` | 服务端 | 下载端点 |
| `machine_id` | string(128) | 否 | 同 `ClientEvent.machine_id` | 客户端 | 机器维度归因 |
| `student_id` | string(64) | 否 | 可空 | 客户端 | 学生维度归因 |
| `created_at` | datetime | 否（服务端生成） | 上传时间 | 服务端 | 保留期清理 |

下载权限：仅 `ADMIN`；教师与学生一律 403。`filename` 与 `storage_path` 由服务端控制，客户端不得指定落盘路径。

---

## 5. `FeedbackTicket`（反馈工单，M1a）

| 字段名 | 类型 | 必填 | 取值域 | 产出方 | 消费方 |
|---|---|---|---|---|---|
| `ticket_id` | integer | 否（服务端生成） | 自增 | 服务端 | 学生端「我的反馈」 |
| `student_id` | string(64) | 是 | 允许空串（未登录也可提交，带上下文即可） | 客户端 | 学生端过滤 |
| `category` | string enum | 是 | 8 类封闭枚举，取值由 M1a 定稿，v1 不新增 | 客户端 | 分诊 |
| `content` | string | 否 | 正文，可为空（只带上下文也算有效工单） | 客户端 | 人工处理 |
| `context` | object | 是 | 至少含 `app_version` / `assignment_id` / `p` / `bvid` / `correlation_id` / `recent_logs`(最近 20 条) / `current_page` | 客户端 | 复现 |
| `correlation_id` | string(64) | 否 | 与同一次操作上报的事件同值 | 客户端 | 事件↔工单串联 |
| `status` | string enum | 否（服务端维护） | `pending` → `accepted` → `fixed` → `replied` → `closed` | 服务端 | 学生端只读展示 |
| `operator` | string | 否 | 每次状态变更记录操作人 | 服务端 | 审计 |
| `changed_at` | datetime | 否 | 每次状态变更记录时间 | 服务端 | 审计 |
| `created_at` | datetime | 否（服务端生成） | 创建时间 | 服务端 | 列表排序 |

状态机只许前进，`fixed` 之前不得对学生展示「已修复」文案；学生端只列内部状态值。

---

## 6. 两版差异与本契约的裁决

| # | 差异点 | 洪版（已落地） | 廖版（文档） | 本契约裁决 |
|---|---|---|---|---|
| 1 | `student_id` 必填性 | 模型 `blank=True, default=""`，视图静默接受空 | 列为「必需」 | **可空**（以落地实现为准，崩溃场景确实可能无身份） |
| 2 | `dedup_key` 必填性 | 缺省时服务端生成 `gen-<uuid>` | 客户端必须提供 | 可缺省；客户端能提供就必须提供，便于重发幂等 |
| 3 | `correlation_id` | 无此字段 | 顶层字段 | 保留（并集）。落库前需洪版补列，见 §9 未决 1 |
| 4 | `fingerprint` | 有，服务端 `sha1` 计算 | 无 | 保留。**不得用作幂等键**：同一异常报 10 次必须留 10 条，只聚合计数 |
| 5 | `client_event_at` | 有 | 只有 `created_at` | 保留。两者并存：前者是客户端时间（不可信），后者是接收时间（可信） |
| 6 | `assignment_id` 长度 | 128 | 64 | 取 128 |
| 7 | `machine_id` 长度 | 128 | 64 | 取 128 |
| 8 | 认证 | 必须带 `Authorization: Bearer <TELEMETRY_API_TOKEN>`，否则 401；未配置令牌 503 | 「未登录可报，不强制 Django session」 | **令牌 ≠ 登录态**：不要求 Django session（未登录学生可报），但**必须有客户端令牌**。两者是两件事，不得混为一谈。令牌值只走环境变量，不进代码、不进日志 |
| 9 | 限流阈值 | `TELEMETRY_MAX_EVENTS_PER_HOUR` 默认 **30** | 单 `student_id` **500**/小时 | **以代码为准，不以文档为准**：默认 30，环境变量可调。廖版写的 500 是**设计值，未落地** |
| 10 | 限流键 | 机器优先 → 学生 → IP | 仅 `student_id` | 取洪版三级键：`machine:` > `student:` > `ip:`；超限整批 429，不做部分写入 |
| 11 | 响应体 | `{"accepted", "deduped", "received"}` | `{"ok": true, "accepted", "duplicates", "rejected"}` | **以落地为准**：`{"accepted","deduped","received"}`，无 `ok`、无 `duplicates`、**无逐条 `rejected`** |
| 12 | 批量上限 | 50（`TELEMETRY_MAX_BATCH_EVENTS`），超出 400 | 50，超出 400 | 一致，取 50 |
| 13 | 错误码 | `{"error": "<code>"}` 扁平字符串 | 同上并附 `retry_after` | 取扁平的 `{"error": code}`；429 暂不带 `retry_after`，客户端按固定退避 |

配置项默认值来自 `homework_web/settings.py:191-196`，客户端不得假定 500 或 60。

> **最容易被写错的一条**：批量里**任一条非法则整批 400**，服务端不返回逐条 `rejected`，也不「坏的挑出来、好的照收」——校验在写库前逐条跑，遇到第一条错误立刻整批返回。客户端若按廖版 `rejected` 数组写解析会全挂，且会误以为部分事件已入库而不再重发。整批原子性是刻意设计：半批入库会让限流计数与幂等去重都失去可解释性。

---

## 7. 端点

| 方法 | 路径 | 载荷 | 成功 | 失败 |
|---|---|---|---|---|
| POST | `/api/telemetry/events/` | `{"events": [ClientEvent, ...]}`，也接受单条对象 | `200 {"accepted", "deduped", "received"}` | 400 载荷错（**任一条非法即整批**）/ 401 无令牌 / 429 超限 / 503 未配置令牌 |
| POST | `/api/telemetry/log-packages/` | multipart：`file` + `machine_id` + `student_id` | `201 {"package_id", "size_bytes", "sha256"}` | 413 超 5 MB / 400 无文件 / 401 无令牌 |
| GET | `/api/telemetry/log-packages/<package_id>/` | — | 200 文件流 | 401 未登录 / 403 非管理员 |
| POST | `/api/feedback/` | `{student_id, category, content, context, correlation_id}` | `201 {"ticket_id", "status": "pending", "created_at"}` | 400 `category` 不在枚举内 |
| GET | `/api/feedback/mine/?student_id=xxx` | — | 200 工单数组 | 400 缺 `student_id` |

三个 `401` 语义要分清：无令牌是 **401**、服务端未配置令牌（环境变量缺失或短于 16 字符）是 **503**、log-package 下载未登录是 **401 但属于 Django 登录态**（与客户端令牌无关）。401 不得重试，503 说明环境没配好、重试也没用。

幂等语义：同一 `dedup_key` 重发 3 次，库中只留 1 条，其余计入 `deduped`，**不返回错误**。客户端收到 429/5xx 必须静默丢弃，不弹窗、不重试打扰学生。

---

## 8. 变更规则

1. **字段只增不改语义。** 新增字段一律可选、服务端缺省即降级，不得让旧客户端因缺字段被拒。
2. **改语义必须升版本号。** 判定标准：同一字段名在旧数据与新数据里含义不同、单位不同、枚举值不同、可空性由可空变必填——四条命中其一即视为破坏性变更，升 `v2` 并在首行版本标识同步（本文首行即唯一版本声明处，不在正文重复写）。
3. **枚举只许加值须评估。** `event_type` 与 `failure_reason` 是封闭白名单，加值属于下游必须同步的破坏性变更，同样升版；`reason_code` 的三值白名单被 K3 硬编码，加值同样升版。
4. **删字段 = 升版。** 不保留「废弃但兼容」的中间态：删就升，避免消费方读到 `null` 与「不存在」两种形态。
5. **消费方义务：忽略未知字段。** 服务端与 H2 都不得用 `set(keys) == EXPECTED` 全等校验；新客户端送的额外键必须被丢弃而不是报错。
6. **隐私口径变更不改接口结构。** 若后续拍板允许带姓名/学校，只改填充逻辑，不新增顶层字段，不升版。

---

## 9. 实现落点

| 环节 | 文件 |
|---|---|
| 模型 | `源码工作区/v0714-independent-20261024/02_后端/homework_web/telemetry/models.py`（`ClientEvent` / `EventFingerprint` / `LogPackage`） |
| 视图 | 同目录 `telemetry/views.py`（`_parse_event` 校验、`post_events` 批量+幂等+限流、`upload_log_package`、`download_log_package`） |
| 路由 | 同目录 `telemetry/urls.py` |
| 指纹 | 同目录 `telemetry/fingerprint.py`（`compute_fingerprint`，前 5 帧去行号） |
| 配置 | 同目录 `homework_web/settings.py:189-196` |
| 保留清理 | 同目录 `telemetry/management/commands/purge_client_errors.py`（90 天） |
| 未落地 | `correlation_id`、`FeedbackTicket`、`POST /api/feedback/`、`GET /api/feedback/mine/` 在 dev 分支**尚无实现**；两套 telemetry 合并中，见 T-A1 |

---

## 10. 未决项（不阻塞 mock，但阻塞联调）

1. `correlation_id` 需在 `ClientEvent` 补列并加索引；在补列前，工单与事件只能靠 `student_id + 时间窗` 弱关联。
2. `FeedbackTicket.category` 的 8 个枚举值需 M1a 定稿后回填本表；在定稿前客户端不得自造值。
3. 限流取值**已裁决**：以代码为准，默认 30、环境变量可调；廖版 500 仅为设计值、未落地。本条不再作为待确认项，线上若调至 500 属配置变更，不改契约。
