# REQ-SC35-ROUTE：学生令牌学习仪表盘路由落盘

> 状态：待主控落盘（红级文件 `dashboard/urls.py`，实现 worker 不许自己改）。
> 分支：`release/0.13.0`｜HEAD：`b423cca`｜日期：2026-12-01。
> 前置已满足：视图与测试先行通过（见 `plans/SC-35-verify.md`：SC-35-3 9 例
> 令牌隔离测试全绿，用临时 urlconf 验同一路由形态；沿用 REQ-GATE33 模式，
> 主控只落路由，不改视图）。

## 一、要加的路由

文件：`02_后端/homework_web/dashboard/urls.py`（红级）

在 `path("api/assignments/insights/", ...)` 一行之后插入：

```python
    # ==== SC-35 begin ====
    # 学生令牌学习仪表盘（只读）：DeviceToken 鉴权，只返回令牌本人数据。
    # 视图与测试已先行通过（见 plans/SC-35-verify.md），主控只落路由。
    path("api/student/learning-dashboard", learning_dashboard_views.student_learning_dashboard, name="student-learning-dashboard"),
    # ==== SC-35 end ====
```

同时把 `learning_dashboard_views` 加进该文件顶部的 `from . import (...)`
导入表（与 `telemetry_visibility`、`error_dashboard` 同列）。

## 二、视图对应关系

| 路由 | 视图 | 位置 |
|---|---|---|
| `GET /api/student/learning-dashboard` | `student_learning_dashboard` | `02_后端/homework_web/dashboard/learning_dashboard_views.py`（新建，已落盘） |
| 取数 | `build_student_dashboard(user, assignment_key="")` | 同文件 |

视图行为（测试已覆盖）：

- `Authorization: Bearer <DeviceToken 原文>` 鉴权；无令牌 401、伪造/撤销令牌 401；
- 令牌属于教师/管理员账号 → 403；
- 请求 `school_name`/`student_name` 与令牌身份不一致 → 403；
- 请求的作业不在本人目标范围内、且本人也没有该作业的提交 → 404；
- 只返回本人数据：本人记录、本人六区块（完成率/按时率/有效时长/正确率 None/
  剩余/本人风险带 detail）。

## 三、冲突检查

- 全库无既有 `api/student/*` 路由（只有学生页面 `path("student/", ...)`，
  前缀不同，不冲突）；
- 不与 `api/assignments/<str:assignment_id>/` 冲突（路径段不同）；
- 新路由只做加法，不动既有路由、视图与输出。

## 四、落盘后复核

主控落盘后，在真实 urlconf 下重跑：

```powershell
$env:DJANGO_SECRET_KEY = 'test-only-sc35-secret-key-20261201'
$env:DJANGO_DATABASE_PATH = 'D:\r2\sc35\test_route.sqlite3'
$env:REVIEW_DATABASE_PATH = 'D:\r2\sc35\no-such-review.db'
$env:DJANGO_DEBUG = 'false'
D:\Dev\StudyCheck\.venv-studycheck\Scripts\python.exe manage.py test dashboard.tests_student_token_scope -v 1
```

该测试文件内的临时 urlconf 与真实路由同形；落盘后应把测试改回真实
urlconf（删临时 `urlpatterns` 与 `ROOT_URLCONF` 覆盖）再跑一遍——
此项由主控定是否在落盘轮次做，本文件只记录。
