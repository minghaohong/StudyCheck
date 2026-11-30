# SC-34 Gate 5：看板可见性端到端验证证据（2026-12-01）

- 运行时间：2026-11-30T20:32:07.058+00:00
- 服务：本地真实 Django WSGI HTTP（http://127.0.0.1:60294，CI 同款测试环境变量，库为临时目录）

## 请求

- `POST http://127.0.0.1:60294/api/telemetry/events/`
- 认证：`Bearer nrCf***（运行时随机生成，全文不入证据）`
- 请求体（脱敏，均为验证专用合成值）：`{"event_type": "video_error", "student_id": "gate5-verify-student", "machine_id": "gate5-4221d681317e429f95d9b998d651bdea", "assignment_id": "GATE5-VIS-VERIFY", "app_version": "0.13.0", "payload": {"course": "验证课程-GATE5", "bvid": "BV1GATE5XY01", "p": 1, "failure_reason": "video_unavailable"}, "dedup_key": "gate5-af9bbe5ee0dc4b5c82e4d5e182e6dc96", "correlation_id": "f0f6c8c7e50a4cec8542cdcad4a20978", "client_event_at": "2026-12-01T04:32:07+08:00"}`

## 投递

- 投递时间：2026-11-30T20:32:07.058+00:00
- HTTP 状态：200
- 响应体：`{"accepted": 1, "deduped": 0, "received": 1}`
- dedup_key：`gate5-af9bbe5ee0dc4b5c82e4d5e182e6dc96`
- correlation_id：`f0f6c8c7e50a4cec8542cdcad4a20978`

## 可见性

- 验证方式：HTTP 投递 + ORM/H2 聚合 + 教师只读路由 test client
- 首次可见时间：2026-11-30T20:32:07.529+00:00
- 耗时：0.47 秒（轮询 1 次）
- fingerprint：`af86fcb97c9a8371b7d364068ac5a5d38d20ad2f`
- H2 聚合 group_id：`VID-GATE5-VIS-VERIFY-BV1GATE5XY01-p1`，命中：True

## 结论

- API/service 层：**PASS**
- 教师浏览器真链路：**BLOCKED** — 教师只读路由已入库，但仍缺真实浏览器登录/页面渲染/点击链路；本脚本使用 Django test client force_login，不等于浏览器 GUI 冒烟。
