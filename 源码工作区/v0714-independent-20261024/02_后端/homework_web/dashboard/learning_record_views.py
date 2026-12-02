# -*- coding: utf-8 -*-
"""SC-14 教师端周 MD 压缩包下载。

``GET /teacher/api/learning-records/<student_id>/week-pack?week_start=YYYY-MM-DD``

- 只读：教师 / 管理员可下载；未登录 302（跳登录页），学生 403。
- ``week_start`` 缺省为本周一（Asia/Shanghai）；非法日期 400。
- 学生不存在（无该 student_id 的 Profile 用户名，也无该学生的任何事件）→ 404。
- 包内恒为 7 个 MD（缺失日为"当日无学习事件"MD），文件名
  ``学习过程记录{日期}.md``；zip 文件名含学生标识与周起止。

路由挂载点在 ``dashboard/urls.py``（红级文件，由主控落路由
REQ-SC14-ROUTE），本模块不改路由。测试用 ``tests_learning_record`` 的
临时 urlconf 挂同一条路径。
"""
from __future__ import annotations

from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

from django.http import HttpResponse, JsonResponse
from django.utils import timezone as dj_timezone
from django.views.decorators.http import require_GET

from accounts.models import Profile
from telemetry.models import LEARNING_EVENT_TYPES, ClientEvent

from . import learning_record
from .access import roles_required

DAY_TZ = ZoneInfo("Asia/Shanghai")


def _parse_week_start(request) -> date | None:
    raw = (request.GET.get("week_start") or "").strip()
    if not raw:
        today = dj_timezone.now().astimezone(DAY_TZ).date()
        return today - timedelta(days=today.weekday())
    try:
        return date.fromisoformat(raw)
    except ValueError:
        return None


@require_GET
@roles_required("teacher", "admin")
def week_pack(request, student_id: str):
    """教师端下载某学生一周的过程 MD 压缩包。"""
    week_start = _parse_week_start(request)
    if week_start is None:
        return JsonResponse({"error": "invalid_week_start"}, status=400)
    student_id = (student_id or "").strip()
    if not student_id:
        return JsonResponse({"error": "missing_student_id"}, status=400)
    exists = (
        Profile.objects.filter(user__username=student_id).exists()
        or ClientEvent.objects.filter(student_id=student_id).exists()
    )
    if not exists:
        return JsonResponse({"error": "student_not_found"}, status=404)
    week_end = week_start + timedelta(days=6)
    start_dt = datetime.combine(week_start, datetime.min.time(), tzinfo=DAY_TZ)
    end_dt = datetime.combine(week_end + timedelta(days=1), datetime.min.time(), tzinfo=DAY_TZ)
    events = list(
        ClientEvent.objects.filter(
            student_id=student_id,
            event_type__in=LEARNING_EVENT_TYPES,
            created_at__gte=start_dt,
            created_at__lt=end_dt,
        ).order_by("created_at")
    )
    zip_bytes, _names = learning_record.build_week_pack(events, student_id, week_start)
    filename = f"learning-records-{student_id}-{week_start.isoformat()}_to_{week_end.isoformat()}.zip"
    response = HttpResponse(zip_bytes, content_type="application/zip")
    response["Content-Disposition"] = f'attachment; filename="{filename}"'
    return response
