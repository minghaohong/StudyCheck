# -*- coding: utf-8 -*-
"""学生徽章只读接口（0.15.0 第一批 O2 新增）：1 个新接口，只新增。

``GET /api/student/badges/`` —— 学生查自己的徽章（课程完成 + 里程碑），
展示在客户端个人页。

身份口径与 ``GET /api/library/my-claims/`` 完全相同：``student_id`` +
``school_name`` 查询参数，无令牌；只返回与这两个参数完全匹配的记录，
学生查不到别人的徽章。缺 ``student_id`` → 400；查无此人 → 空列表
（与 ``api_assignment_list`` 的口径一致，不泄露存在性）。

徽章只有展示与激励作用，不挂钩成绩、不发证、不做 PDF 证书、不做对外
可验证的徽章标准。
"""
from __future__ import annotations

from django.views.decorators.http import require_GET

from ..models import StudentBadge
from .api import _api_error, _api_json, _resolve_student_scope


def _badge_dict(record: StudentBadge) -> dict:
    definition = record.badge
    item = record.library_item
    return {
        "badge_code": definition.code,
        "name": definition.name,
        "description": definition.description,
        "icon": definition.icon,
        "kind": definition.kind,
        "course_key": item.course_key if item is not None else None,
        "course_title": item.title if item is not None else None,
        "awarded_at": record.awarded_at.isoformat() if record.awarded_at else None,
        "source": record.source,
        "detail": record.detail or {},
    }


@require_GET
def student_badges(request):
    student_id = str(request.GET.get("student_id") or "").strip()
    school_name = str(request.GET.get("school_name") or "").strip()
    if not student_id:
        return _api_error("missing_student_id", "缺少 student_id 参数。", 400)
    scope = _resolve_student_scope(student_id, school_name)
    if scope is not None:
        school_name = scope[0]
    records = (
        StudentBadge.objects.filter(student_id=student_id, school_name=school_name)
        .select_related("badge", "library_item")
        .order_by("-awarded_at", "-id")
    )
    return _api_json({
        "student_id": student_id,
        "school_name": school_name,
        "badges": [_badge_dict(record) for record in records],
    })
