# REQ-SC14-ROUTE（草稿，待总协调审批落盘）

> SC-14 学习记录器 · 路由草稿。实现方只写草稿、不改红级文件。
> 红级文件：`02_后端/homework_web/dashboard/urls.py`（另涉 `telemetry/urls.py` 时同理）。

## 背景

视图与测试已实现并通过（`dashboard/learning_record_views.py::week_pack`，
测试 `dashboard/tests_learning_record.py::WeekPackApiTests`，临时 urlconf
挂载同一路径验证通过）。学习事件上报复用现有端点
`POST /api/telemetry/events/`，不新增上报路由。

## 请求落盘

在 `dashboard/urls.py` 的 SC-34 区块之后追加：

```python
# ==== SC-14 begin ====
# 教师/管理员下载某学生一周的过程 MD 压缩包（基于 ClientEvent 学习事件）。
path(
    "teacher/api/learning-records/<str:student_id>/week-pack",
    learning_record_views.week_pack,
    name="teacher-api-learning-records-week-pack",
),
# ==== SC-14 end ====
```

并在文件顶部 import 列表中追加 `learning_record_views`。

## 落盘后验证

- `python manage.py test dashboard.tests_learning_record -v 1` 仍全绿；
- 教师登录后 `GET /teacher/api/learning-records/<学生>/week-pack?week_start=YYYY-MM-DD`
  返回 200 且 Content-Type 为 `application/zip`。
