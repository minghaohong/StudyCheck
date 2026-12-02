# -*- coding: utf-8 -*-
"""SC-34 错误看板：教师/管理员只读 JSON 端点。

``GET /teacher/api/error-dashboard?from_version=&to_version=&version=&days=&limit=&bucket=``

- 只读、只查、不写；数据来自 ``telemetry.ClientEvent`` 真实入库数据，
  **不使用 fixture**。
- 登录 + 角色（teacher/admin）后才可访问，复用 ``dashboard.access.roles_required``。
- 默认只取最近 30 天（``days`` 参数可调，1~90），事件数上限 20000，
  超出按 ``created_at`` 升序截断（保旧弃新——看板看趋势，丢最近反而不对，
  故取值时按升序取满上限，保证窗口内最早的数据完整）。
- payload 白名单 + 截断脱敏，不回传完整崩溃栈与学生姓名。

路由挂载点在 ``dashboard/urls.py``（红级文件，由主控落路由 REQ-SC34-ROUTE），
本模块不改路由。测试用 ``tests_error_dashboard`` 的临时 urlconf 挂同一条路径。
"""

from __future__ import annotations

from datetime import timedelta

from django.http import JsonResponse
from django.utils import timezone as dj_timezone
from django.views.decorators.http import require_GET

from telemetry.models import ClientEvent

from . import error_analytics
from .access import roles_required

SCHEMA = "studycheck.error_dashboard.v1"

DEFAULT_WINDOW_DAYS = 30
MAX_WINDOW_DAYS = 90
MAX_EVENTS = 20000
MAX_LIMIT = 50

RATE_DEFINITION = (
    "该版本 error/crash/video_error 事件数 / 该版本全部 telemetry 事件数 * 100"
    "（事件层无使用人数/使用时长口径，不虚构分母）；分母 0 → None"
)


def _as_int_param(request, name: str, default: int):
    """解析整型查询参数；非法返回 ``None``（视图层转 400）。"""
    raw = (request.GET.get(name) or "").strip()
    if not raw:
        return default
    try:
        return int(raw)
    except ValueError:
        return None


@require_GET
@roles_required("teacher", "admin")
def error_dashboard(request):
    """教师/管理员只读错误看板 JSON。"""
    from_version = (request.GET.get("from_version") or "").strip()
    to_version = (request.GET.get("to_version") or "").strip()
    version = (request.GET.get("version") or "").strip()
    bucket = (request.GET.get("bucket") or "day").strip()
    if bucket not in error_analytics.BUCKETS:
        return JsonResponse({"error": "invalid_bucket"}, status=400)
    days = _as_int_param(request, "days", DEFAULT_WINDOW_DAYS)
    if days is None or not 1 <= days <= MAX_WINDOW_DAYS:
        return JsonResponse({"error": "invalid_days"}, status=400)
    limit = _as_int_param(request, "limit", error_analytics.DEFAULT_LIMIT)
    if limit is None or not 1 <= limit <= MAX_LIMIT:
        return JsonResponse({"error": "invalid_limit"}, status=400)

    since = dj_timezone.now() - timedelta(days=days)
    events = list(
        ClientEvent.objects.filter(created_at__gte=since)
        .order_by("created_at")
        .values(
            "event_type",
            "student_id",
            "app_version",
            "payload",
            "fingerprint",
            "created_at",
        )[:MAX_EVENTS]
    )

    compare = None
    if from_version and to_version:
        compare = error_analytics.compare_versions(events, from_version, to_version)
    elif not from_version and not to_version:
        # SC-34 #5 默认版本配对：不带 from/to 时自动对比最新两个版本，
        # 不用手动拼 ?from_version=&to_version=。
        pair = error_analytics.default_version_pair(events)
        if pair is not None:
            compare = error_analytics.compare_versions(events, pair[0], pair[1])

    return JsonResponse(
        {
            "schema": SCHEMA,
            "generated_at": dj_timezone.now().replace(microsecond=0).isoformat(),
            "window_days": days,
            "event_total": len(events),
            "error_rate_definition": RATE_DEFINITION,
            "rates": error_analytics.version_rates(
                events, from_version=from_version or None, to_version=to_version or None
            ),
            "top_fingerprints": error_analytics.top_fingerprints(
                events, version=version or None, limit=limit
            ),
            "trend": error_analytics.trend(events, version=version or None, bucket=bucket),
            "affected_students": error_analytics.affected_students(
                events, version=version or None
            ),
            "compare": compare,
        }
    )
