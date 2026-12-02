# SC-34 错误看板数据层实现证据（2026-12-01）

- 分支：`release/0.13.0`（无 git 写操作；红级文件零改动）
- 实现日期：2026-12-01
- 数据源：`telemetry.ClientEvent` 真实入库数据——**不使用 fixture**
  （`ERROR_FIXTURE_PATH` 在当前源码树不存在，本次实现也不引入该机制；
  此前 PDF 覆盖表 SC-34-1"看板仍读造数据 fixture"的缺口在数据层闭合）。

## 新增文件

| 文件 | 内容 |
|---|---|
| `源码工作区/v0714-independent-20261024/02_后端/homework_web/dashboard/error_analytics.py` | 聚合层 5 个纯函数（兼容 ClientEvent 实例与 dict） |
| `源码工作区/v0714-independent-20261024/02_后端/homework_web/dashboard/error_dashboard.py` | 教师/管理员只读 JSON 视图 `GET /teacher/api/error-dashboard` |
| `源码工作区/v0714-independent-20261024/02_后端/homework_web/dashboard/tests_error_dashboard.py` | 18 个测试（聚合层 + API 权限/参数/窗口） |
| `docs/evidence/SC-34/error-dashboard-implementation-20261201.md` / `.json` | 本证据 |

## 口径（明确定义，不编造分母）

- **错误率** = 该版本 `error/crash/video_error` 事件数 / 该版本全部 telemetry
  事件数 × 100（两位小数）；分母 0 → `None`。事件层没有"总使用人数/总使用
  时长"，不虚构用户数。
- **受影响学生** = `student_id` 去重计数；空白（匿名/未填）不计入。
- **趋势** = 按服务端 `created_at` 日/小时聚合 error/crash/video_error 数。
- **样本脱敏** = payload 白名单键（course/bvid/p/failure_reason/reason_code/
  error_type/message/exception）+ 截断 160 字符；堆栈样文本整段
  `[stack elided]`；`student_name` 等白名单外键整键不出现。
- **API 窗口** = 默认最近 30 天（`days` 参数 1~90），事件上限 20000，
  指纹 `limit` 1~50（默认 10）。

## 端点行为

- `GET /teacher/api/error-dashboard?from_version=&to_version=&version=&days=&limit=&bucket=`
- 权限：`roles_required("teacher", "admin")`——未登录 302、学生 403、
  教师/管理员 200、POST 405。
- 返回键：`schema="studycheck.error_dashboard.v1"`、`generated_at`、
  `window_days`、`event_total`、`error_rate_definition`、`rates`、
  `top_fingerprints`、`trend`、`affected_students`、`compare`。
- `compare` 仅在同时带 `from_version`+`to_version` 时返回
  `rate_a/rate_b/delta/direction`（delta = 新 − 旧；任一侧无事件 → 全 None）。
- 非法 `bucket`/`days`/`limit` → 400。

## 测试实跑

```
cd 02_后端/homework_web
DJANGO_DEBUG=true python manage.py test dashboard.tests_error_dashboard
→ Ran 18 tests ... OK（18/18 通过）
```

覆盖点：错误率口径（0.12.0 = 2 log+1 crash → 33.33）、分母 0 → None、
`app_version` 空不计、Top10 截断与降序、version 过滤、limit≤0 → 空、
样本脱敏（无 student_name/traceback）、趋势 day/hour 桶 + log 不计入 +
非法 bucket ValueError、受影响学生去重（空白不计）、compare delta/direction、
缺侧 compare 全 None、权限四态、非法参数 400、days 窗口过滤、POST 405。

回归冒烟：`dashboard.tests_sc33_config` + `dashboard.tests_repair_queue`
共 11 tests OK，既有行为未受影响。

## 结论（不 claim 完全 PASS）

- **数据/实现层：PASS** —— 5 项验收能力（按版本错误率、Top10 指纹、趋势、
  受影响学生数、版本对比）全部在 `error_analytics.py` 实现并有测试；
  数据来自 `ClientEvent` 真实入库路径，非 fixture；教师登录只读 JSON 可访问。
- **SC-34 verify 表 #5（灰度真链路）：仍 FAIL/BLOCKED** —— 无测试服/生产
  灰度真实数据；"默认版本配对"未实现（需显式 `?from_version=&to_version=`，
  默认配对涉及配置/路由决策，见 REQ）；教师浏览器 GUI 链路 BLOCKED（本实现
  为 JSON 端点，页面未做，测试用 force_login 不等于浏览器冒烟）。

## REQ（需主控落地，红级文件）

**REQ-SC34-ROUTE 已由主控落地（2026-12-01 05:40）**：`dashboard/urls.py` 已导入 `error_dashboard` 并追加：

```python
path("teacher/api/error-dashboard", error_dashboard.error_dashboard, name="teacher-api-error-dashboard"),
```

落路由后主控复跑：

```bash
export DJANGO_SECRET_KEY="ci-test-only-dummy-secret-key-not-for-production-0123456789abcdef0123456789"
export DJANGO_DEBUG="false"
export DJANGO_DATABASE_PATH="/d/Dev/StudyCheck/tmp/sc34b.sqlite3"
export REVIEW_DATABASE_PATH="/d/Dev/StudyCheck/tmp/sc34b-review.sqlite3"
/d/Dev/StudyCheck/.venv-studycheck/Scripts/python.exe manage.py test dashboard.tests_error_dashboard dashboard.tests_sc33_config -v 1
```

```text
Ran 29 tests in 3.847s
OK
```

**REQ-SC34-DEFAULT-PAIRING 未实现**：默认版本配对仍需测试服/生产灰度期配置；当前只能显式 `?from_version=&to_version=`。教师浏览器 GUI 链路仍 BLOCKED。

## 剩余动作

1. 主控落 REQ-SC34-ROUTE；
2. 测试服/生产灰度真实数据 + 真链路计时（Gate 5，≤5 分钟口径）；
3. `from_version/to_version` 默认配对（灰度期基线版本写死或配置化）；
4. 教师浏览器 GUI（页面/截图冒烟）。
