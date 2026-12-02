# REQ-GATE33：SC-33 #2 后台配置端点需要落两条路由

> 提出人：sc33-config agent｜日期：2026-12-01｜分支：release/0.13.0
> 原因：`dashboard/urls.py` 为红级禁改文件，本 agent 不得修改，路由由主控统一落。

## 请求内容

在 `02_后端/homework_web/dashboard/urls.py` 的 `urlpatterns` 中追加两条路由
（同一端点、两种方法，视图已实现并测试通过）：

```python
from . import sc33_config

# ==== SC-33 #2 规则参数后台可配（教师/管理员）====
# GET 读当前参数/配置路径/最后审计；POST 改参数并写审计（校验在 receiver）。
path("teacher/api/sc33-params", sc33_config.sc33_params, name="teacher-api-sc33-params"),
```

只需一条 `path(...)`：视图内部用 `require_http_methods(["GET", "POST"])` 分流，
GET 与 POST 共用 `/teacher/api/sc33-params`。

## 约束说明

- 视图自带 `@roles_required("teacher", "admin")`（含 login_required），路由无需再加权限。
- 未豁免 CSRF；POST 走标准 CSRF 流程。
- 前置排序无要求：路径段 `sc33-params` 不会与 `api/assignments/<str:assignment_id>` 等动态段冲突。
- 位置建议：放在 `teacher/api/telemetry-visibility` 那组附近，注释风格一致。

## 验收方式

主控落路由后执行（DJANGO_DEBUG=true 为本地跑测前置，settings.py 红级不改）：

```
cd 02_后端/homework_web
set DJANGO_DEBUG=true
..\.venv-studycheck\Scripts\python.exe manage.py test dashboard.tests_sc33_config -v 1
```

预期：11 个用例全部通过（测试已用"完整站点 urlconf + 本路由"验证过同一路由形态）。

## 关联文件

- 视图：`dashboard/sc33_config.py`（本次新增）
- 测试：`dashboard/tests_sc33_config.py`（本次新增）
- 证据：`docs/evidence/SC-33/backend-config-20261201.md`
