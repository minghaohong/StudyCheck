# 客户端错误回传接口契约（L3 / M5）

> 状态：M5 服务端已实现（`telemetry/` app，分支 `dev/muse-taskbook`，待上线）；
> 客户端上报（L3/L2）与聚合看板（H2/H3）待联调。
> 三方分工：模型与接口归廖一涵 L3；存储、限流、保留清理与日志包权限
> 归洪铭浩 M5；聚合视图与看板归黄恩琪 H2/H3。不要各建一套。

## 1. 通用

- 基地址：与教师后台同一 Django 服务（生产监听 `127.0.0.1:18800`，Caddy 反代）。
- 认证：`Authorization: Bearer <TELEMETRY_API_TOKEN>`。
  令牌值只走服务器环境变量 `TELEMETRY_API_TOKEN`（≥16 字符），不进代码、不进日志。
  未登录也能报（崩溃时可能没有会话），但必须带令牌——无令牌 `401`，
  未配置令牌时服务端返回 `503 telemetry_not_configured`。
- 上报不带学生姓名/学校，统一 `student_id`（任务书 §四决策 1）。
- 机器标识键：`machine_id`（匿名机器 ID，由客户端生成并持久化；
  廖一涵 6 问第 3 问如改口径，以该回复为准，本字段名随之改）。
- 所有时间均为 UTC ISO-8601；服务端接收时间以 `created_at` 为准。

## 2. 上报事件

### `POST /api/telemetry/events/`

请求体（二选一）：单个事件对象，或 `{"events": [...]}`（单次最多 50 条，超限 `400 batch_too_large`）。

事件字段：

| 字段 | 必填 | 说明 |
|---|---|---|
| `event_type` | 是 | `log` / `crash` / `video_error` |
| `student_id` | 否 | 学生 ID（不带姓名/学校） |
| `machine_id` | 否 | 匿名机器 ID（限流键首选） |
| `assignment_id` | 否 | 作业 ID |
| `app_version` | 否 | 客户端版本，如 `0.12.1` |
| `payload` | 否 | 对象，事件内容（见 §3） |
| `dedup_key` | 否 | 幂等键；同一键重发 3 次库里只留 1 条。不提供时服务端每条生成随机键 |
| `client_event_at` | 否 | 客户端事件时间（ISO-8601） |

成功 `200`：`{"accepted": n, "deduped": m, "received": total}`。

错误：`401` 无令牌；`400` JSON 非法 / 字段非法 / 批量超限；
`429 {"error": "rate_limited", "limit": 30, "window": "1h"}`——每台机器
每小时 30 条（无 `machine_id` 时退化为按 `student_id`，再无则按 IP 只拦
单批超限）。整批原子拒绝，不存一半；客户端收到 429 不报错（L3 约定）。

### 指纹聚合

指纹 `sha1(事件类型 + 堆栈前 5 帧去掉行号)`，存于 `ClientEvent.fingerprint`，
聚合行 `EventFingerprint`（`fingerprint` 主键，`count`、`first_seen`、
`last_seen`、`sample_payload`）。同一异常报 10 次 → 1 个指纹、计 10。

堆栈来源（按顺序取第一个非空）：`payload["stack"]` / `payload["frames"]`
（list，元素为字符串或 `{"file","function"}`，行号丢弃）；
`payload["traceback"]`（标准 traceback 文本，取 `File ...` 行，去行号）。
无堆栈时退化为 `事件类型 + message/error_type/error/reason` 前 200 字符。

## 3. `payload` 键名（L3 客户端侧约定，服务端只存不校验）

- `crash`（L2 崩溃包）：`app_version`、`os`、`traceback`、`recent_actions`。
- `video_error`（L4）：`assignment_id`（课名/作业）、`bvid`、集号、
  原因码 `invalid_video_link` / `video_unavailable` / `non_video_direct_link`。
- `log`：`message`、`level`（可选）。

`correlation_id`（与反馈工单关联）待廖一涵 6 问第 5 问回复后补入本契约。

## 4. 日志包

### `POST /api/telemetry/log-packages/`

multipart，字段 `file`（zip，≤5MB，超限 `413 package_too_large`），
可选表单字段 `machine_id`、`student_id`。无令牌 `401`。
成功 `201`：`{"package_id": "FB-20261126-0001", "size_bytes": n, "sha256": "..."}`。
编号按天从 0001 递增。存储目录 `TELEMETRY_LOG_PACKAGES_DIR`
（默认 `data/telemetry_log_packages`，环境变量可改）。

### `GET /api/telemetry/log-packages/<package_id>/`

仅管理员（`Profile.Role.ADMIN`，含超管）可下载；未登录 `401`，教师 `403`，
不存在 `404`，文件丢失 `404 file_missing`。

## 5. 保留期

保留 90 天（`TELEMETRY_RETENTION_DAYS`，环境变量可改）：

```bash
python manage.py purge_client_errors            # 删 90 天前的事件/指纹/日志包（含磁盘文件）
python manage.py purge_client_errors --dry-run  # 只统计
python manage.py purge_client_errors --days 30  # 改保留天数
```

## 6. 环境变量

| 变量 | 说明 |
|---|---|
| `TELEMETRY_API_TOKEN` | 客户端上报令牌（必填，≥16 字符；部署时设定） |
| `TELEMETRY_RETENTION_DAYS` | 保留天数，默认 90 |
| `TELEMETRY_MAX_EVENTS_PER_HOUR` | 每机每小时上限，默认 30 |
| `TELEMETRY_MAX_BATCH_EVENTS` | 单批上限，默认 50 |
| `TELEMETRY_MAX_LOG_PACKAGE_BYTES` | 日志包上限，默认 5242880（5MB） |
| `TELEMETRY_LOG_PACKAGES_DIR` | 日志包存储目录 |

## 7. 待联调（端到端验收待 L3）

- 断网攒 20 条、联网一次补齐；重发 3 次只留 1 条；超限客户端无异常提示。
- L2 崩溃包字段与本契约 §3 对齐；L4 视频错误走同一接口。
- `correlation_id` 生成与反馈工单关联（廖一涵 6 问第 5 问）。
- 部署时设定 `TELEMETRY_API_TOKEN`（建议与客户端 `api_token` 同值或单设专用值，由负责人定）。

## 8. SC-14 学习事件（新增）

学习事件走同一上报端点 `POST /api/telemetry/events/`，服务端存 `ClientEvent`，
客户端本地另留 jsonl 审计副本（带 `prev_hash` 链，见 `02_后端/docs/learning-record.md`）。

事件类型：`learning_heartbeat` / `video_start` / `video_end` / `submit` /
`page_stay` / `paste`。

`payload` 键名（服务端只存白名单外的可记字段，禁记键见下）：

| 事件 | payload 键 |
| --- | --- |
| `learning_heartbeat` | `video_key`（或 `bvid` + `p`）、`interval_seconds`（距上次心跳秒数） |
| `video_start` / `video_end` | `video_key`（或 `bvid` + `p`）、`position_seconds`（可选） |
| `submit` | `assignment_id`（作业 ID） |
| `page_stay` | `page`（页面名）、`stay_seconds`（停留秒数） |
| `paste` | 只留 `{"occurred": true}`，不带任何内容 |

隐私（客户端与服务端两端过滤）：不记录作答正文、不截屏、不记录按键内容。
禁记键（含子串 `answer` / `screenshot` / `keystroke` / `password` / `token` /
`secret` 的键）会被丢弃；`paste` 上报任何内容都会被服务端替换成
`{"occurred": true}`。

限流：学习事件单独桶，每台机器每小时 600 条（`LEARNING_MAX_EVENTS_PER_HOUR`，
默认 600）；旧三类（`log` / `crash` / `video_error`）仍为每小时 30 条，
两桶分开计数。超限返回 `429 {"error": "rate_limited", "limit": 600, "window": "1h"}`。

客户端合并：同一视频 5 秒内的多次心跳在本地 jsonl 里合并成一条
（`merged_count`、`interval_seconds` 累加）；服务端收到的仍是完整事件流，
MD 统计以服务端事件为准。本地单日事件文件不超过 2MB，写满停写并留
`{日期}.capped` 标记。

教师端周 MD 压缩包（路由待主控落盘，见 REQ-SC14-ROUTE）：
`GET /teacher/api/learning-records/<student_id>/week-pack?week_start=YYYY-MM-DD`，
教师/管理员可下载，学生 403，未登录 302，不存在学生 404，非法日期 400。
包内恒为 7 个 MD，文件名 `学习过程记录{日期}.md`。

## 9. 错误日志反馈（2026-12-06 新增，后端可见性 + 错误转工单）

上报与存储见 §2–§5（0.13.0 已落地）。本节只补管理侧：教师/管理员
不用先知道标识就能看到错误、把错误转成工单、给工单写回复。

鉴权：以下 4 个接口一律 `dashboard.access.roles_required("teacher", "admin")`
（与 `teacher/api/telemetry-visibility` 同口径）；未登录 302，学生 403。
POST 转工单需带 CSRF token（教师浏览器调用，与 `feedback_transition` 一致）。

### `GET /api/telemetry/errors/`

错误日志列表，按 `created_at` 倒序。默认只含 `log` / `crash` / `video_error`
三类；`event_type=all` 含学习事件。

参数：`event_type`、`fingerprint`、`machine_id`、`student_id`、
`assignment_id`、`app_version`、`since` / `until`（ISO-8601）、
`limit`（默认 50，上限 100）、`offset`（默认 0）。

成功 200：`{"items": [...], "total": n, "limit": n, "offset": n}`。
非法 `event_type` → 400 `invalid_event_type`；非法日期 →
400 `invalid_since` / `invalid_until`。

每条只回安全子集 payload（`course`、`bvid`、`p`、`failure_reason`、
`reason_code`、`exception`），不回完整 traceback（崩溃栈含学生本机路径）。

### `GET /api/telemetry/errors/<id>/`

单条详情：`{"event": {...}, "aggregate": {"fingerprint", "count",
"first_seen", "last_seen"}, "tickets": [...]}`。`tickets` 为
`correlation_id` 相同的工单（id / category / status / reply / created_at）。
未知 id → 404 `not_found`。

### `GET /api/telemetry/fingerprints/`

指纹热榜，按 `count` 倒序。参数：`event_type`（可选）、`days`
（默认 7，1–90，按 `last_seen` 过滤）、`limit`（默认 20，上限 100）。
成功 200：`{"items": [...], "total": n, "limit": n, "days": n}`。

### `POST /api/telemetry/errors/<id>/ticket/`

从一条错误建工单。JSON 体：`category`（必填，8 类封闭枚举之一），
`content`（可选；不填则服务端按事件自动生成摘要）。

工单 `student_id` 取事件值，`correlation_id` 原样复制，`context` 注明
`{"source": "error_log", "event_id", "fingerprint", "event_type",
"machine_id", "app_version"}`，状态 `pending`，同时写流转留痕。
同一 `correlation_id` 只建一张：已有则 200
`{"ticket_id", "status", "existing": true, ...}`，新建则 201
`{"ticket_id", "status", "existing": false, ...}`。
非法分类 → 400 `invalid_category`；未知事件 → 404 `not_found`。

### 工单回复

`FeedbackTicket.reply`（2026-12-06 新增字段）：教师在状态流转时可带
`reply`（`POST teacher/feedback/<id>/transition/` 表单字段或 JSON 体），
有值即写入；学生经 `GET /api/feedback/mine/?student_id=` 的返回里
看到 `reply`。
