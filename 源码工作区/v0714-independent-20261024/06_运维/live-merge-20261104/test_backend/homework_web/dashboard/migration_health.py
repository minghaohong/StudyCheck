# -*- coding: utf-8 -*-
"""部署预检：数据库迁移状态 + 可选依赖状态。

覆盖两类「服务活着但功能已经不可用」的静默降级：

1. **未应用的数据库迁移**（:func:`migration_status`）
2. **缺失的可选依赖**（:func:`dependency_status`）—— 典型是 openpyxl，
   缺了它教学报表导出会静默变成 CSV，教师以为导的是 Excel。

为什么需要这个模块
------------------
本项目**没有**在应用启动或部署脚本里自动执行 `manage.py migrate`。
而 v0.7.0 加了 ``0011_p1_workflow``（补做记录 / 通知中心 / 版本历史），
v0.7.2 又加了 ``0012_masteredissue``（错题「已掌握」）。

如果部署时漏跑迁移，后果不是报错而是**静默降级**：

- ``dashboard_redoattempt`` 不存在 → 补做次数记账写不进去，
  老师设的「允许补做 N 次」又变回无效（v0.7.2 刚修好的问题复发）；
- ``dashboard_masteredissue`` 不存在 → 错题「已掌握」只存在本机，
  换台电脑就丢（v0.7.2 刚修好的问题复发）。

两种降级都被代码刻意设计成「不抛异常、只退化」，所以在日志里看不到
任何异常痕迹，比直接 500 难查得多。因此这里提供一个主动探测函数，
让 ``/health/`` 与部署脚本能把「迁移没跑」显性化。

用法
----
Django 内::

    from dashboard.migration_health import pending_migrations
    pending = pending_migrations()      # None 表示无法判断

命令行::

    python manage.py migrate --check    # 有待办迁移时退出码为 1
"""

from __future__ import annotations

from typing import Any

from django.db import connection
from django.db.migrations.executor import MigrationExecutor


def pending_migrations() -> list[tuple[str, str]] | None:
    """返回尚未应用的迁移，元素为 ``(app_label, migration_name)``。

    返回值三态，调用方必须区分：

    - ``[]``  —— 全部已应用，可以正常服务；
    - 非空列表 —— 有待办迁移，功能可能已静默降级；
    - ``None`` —— 探测失败（数据库连不上、迁移图损坏等），
      **不能当成「没有待办迁移」**，应视为「未知」并单独告警。
    """
    try:
        executor = MigrationExecutor(connection)
        plan = executor.migration_plan(executor.loader.graph.leaf_nodes())
    except Exception:  # noqa: BLE001 - 预检本身绝不能把服务打挂
        return None
    pending: list[tuple[str, str]] = []
    for migration, backwards in plan:
        if backwards:
            # 回滚计划不是「未应用」，不算待办
            continue
        pending.append((migration.app_label, migration.name))
    return pending


#: 可选依赖表：``(模块名, 缺了之后会怎样)``。
#: 只登记「缺失时功能静默降级」的包——硬依赖（Django 等）缺了直接起不来，
#: 不需要预检。
OPTIONAL_DEPENDENCIES: tuple[tuple[str, str], ...] = (
    (
        "openpyxl",
        "教学报表的「导出 Excel」会降级成 CSV（产物能拿到，但不是 xlsx）",
    ),
)


def dependency_status() -> dict[str, Any]:
    """检查可选依赖是否在位。

    只要有一个缺失就整体判为 ``missing``，并在 ``missing`` 列表里说明
    每个包缺了之后具体会怎样——运维看到的是「哪个功能受影响」，
    不是干巴巴的包名。
    """
    missing: list[dict[str, str]] = []
    for module, impact in OPTIONAL_DEPENDENCIES:
        try:
            __import__(module)
        except Exception:  # noqa: BLE001 - 预检不能把服务打挂
            missing.append({"module": module, "impact": impact})
    if not missing:
        return {"state": "ok", "missing": [], "message": "可选依赖齐全。"}
    names = "、".join(item["module"] for item in missing)
    return {
        "state": "missing",
        "missing": missing,
        "message": (
            "缺少可选依赖 %s，相关功能已降级：%s。"
            "请执行 `pip install -r requirements.txt`。"
            % (names, "；".join(item["impact"] for item in missing))
        ),
    }


def migration_status() -> dict[str, Any]:
    """给 health 视图用的结构体，自带人类可读结论。"""
    pending = pending_migrations()
    if pending is None:
        return {
            "state": "unknown",
            "pending": [],
            "message": "无法读取迁移状态，请检查数据库连接。",
        }
    if not pending:
        return {"state": "ok", "pending": [], "message": "数据库结构已是最新。"}
    names = ["%s.%s" % (app_label, name) for app_label, name in pending]
    return {
        "state": "pending",
        "pending": names,
        "message": (
            "有 %d 个迁移尚未应用（%s）。请执行 `python manage.py migrate`，"
            "否则相关功能会静默降级。" % (len(names), "、".join(names))
        ),
    }
