# REQ-SC43-routes：教师后台难度看板路由接入

> 申请人：SC-43 worker｜日期：2026-12-01｜状态：待裁决（未落盘）
> 原因：`02_后端/homework_web/dashboard/urls.py` 为红级文件，本任务不直接改；
> 视图与模板已就绪，只差这一条路由接入。

## 请求

在 `dashboard/urls.py` 的 MD 库路由组（`teacher/md-library/` 附近，第 29–31 行）
新增一行：

```python
from . import difficulty_views  # 与第 3 行的模块导入并列

path("teacher/md-library/difficulty/", difficulty_views.difficulty_board, name="teacher-md-difficulty"),
```

## 对齐点

- 路径与命名与现有三条一致：`teacher/md-library/` + `teacher-md-library`、
  `teacher-md-library-approve`、`teacher-md-library-publish`。
- 视图 `difficulty_views.difficulty_board` 已实现（教师/管理员角色，见
  `dashboard/difficulty_views.py`）；模板
  `templates/dashboard/teacher_md_difficulty.html` 已就绪；模板内只引用已存在的
  `teacher-md-library` / `teacher-assignments` 路由名，不依赖本条新路由名，
  因此本条路由未接入时看板视图仍可单测、模板仍可渲染（已实测）。
- 不改动现有三条路由；不新增除本条外的任何路由。

## 验收

- 登录教师账号访问 `/teacher/md-library/difficulty/` 返回 200，分组
  A/B/C/未分档四组齐全；
- `{% url 'teacher-md-difficulty' %}` 可解析（当前模板未使用，不阻塞）。
