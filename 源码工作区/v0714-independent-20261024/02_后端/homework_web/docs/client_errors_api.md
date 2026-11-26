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
