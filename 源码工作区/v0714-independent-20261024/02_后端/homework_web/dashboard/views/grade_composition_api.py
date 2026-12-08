# -*- coding: utf-8 -*-
"""成绩构成公示接口（0.15.0 L6 新增）：权重写 / 权重读 / 学生端成绩构成读。

只新增，不改现有任何表 / 接口：
- ``POST /api/grade-weights/``：教师 / 管理员写一门课的权重（upsert）。
  会话鉴权 + ``roles_required(TEACHER, ADMIN)``（与教师日历同款）；
  POST 走 ``@require_POST``、不豁免 CSRF（与 ``library_admin`` 的教师
  写接口同款：教师页是浏览器会话，带 CSRF 令牌）。
- ``GET /api/grade-weights/``：教师 / 管理员读权重（可 ``?course_key=``
  单门，不给则列全部）。
- ``GET /api/student/grade-composition/``：学生端读自己的成绩构成。
  DeviceToken 鉴权（``library_api._token_identity``，与笔记同款）：
  成绩是敏感数据，不用日历 / 徽章那种 ``student_id`` 查询参数口径，
  否则任何人按姓名就能枚举别人的分。只返回令牌本人的认领课；没认领
  过的 ``course_key`` 一律 404（不泄露该课是否存在权重配置）。

权重校验规则（与 ``grade_composition.validate_weights`` 同一函数）：
每项 0~100 的整数，三项和必须为 100；不满足一律 400 并在 message 里
写明是哪条规则。权重数字是教师填的数据，服务端绝不给默认值、绝不
硬编码任何一门课的权重。

借鉴说明：学习通“成绩页看考核办法与本人得分”、Canvas Gradebook
加权分类计分的形态只借了思路；本文件实现为自写，未抄代码。
"""
from __future__ import annotations

from django.views.decorators.http import require_http_methods

from accounts.models import Profile
from ..access import roles_required
from ..grade_composition import (
    WeightValidationError,
    grade_weight_dict,
    list_grade_compositions,
    upsert_grade_weight,
)
from ..models import GradeWeight, LibraryItem
from .api import _api_error, _api_json
from .common import _json_body
from .library_api import _token_identity


# ---------------------------------------------------------------------------
# GET /api/grade-weights/（教师读）+ POST /api/grade-weights/（教师写）
# ---------------------------------------------------------------------------

@require_http_methods(["GET", "POST"])
@roles_required(Profile.Role.TEACHER, Profile.Role.ADMIN)
def grade_weights(request):
    if request.method == "POST":
        return _set_grade_weight(request)
    course_key = str(request.GET.get("course_key") or "").strip()
    queryset = GradeWeight.objects.select_related("library_item", "updated_by")
    if course_key:
        queryset = queryset.filter(library_item__course_key=course_key)
    return _api_json({
        "weights": [grade_weight_dict(row) for row in queryset.order_by("library_item__course_key")],
    })


def _set_grade_weight(request):
    body = _json_body(request)
    course_key = str(body.get("course_key") or "").strip()
    if not course_key:
        return _api_error("missing_course_key", "缺少 course_key 参数。", 400)
    item = LibraryItem.objects.filter(course_key=course_key).first()
    if item is None:
        return _api_error("course_not_found", "没有这个 course_key 的课程包。", 404)
    try:
        row, created = upsert_grade_weight(
            library_item=item,
            video_weight=body.get("video_weight"),
            submission_weight=body.get("submission_weight"),
            teacher_weight=body.get("teacher_weight"),
            updated_by=request.user,
        )
    except WeightValidationError as exc:
        return _api_error("invalid_weights", str(exc), 400)
    return _api_json({"created": created, "weights": grade_weight_dict(row)})


# ---------------------------------------------------------------------------
# GET /api/student/grade-composition/（学生端读自己的成绩构成）
# ---------------------------------------------------------------------------

@require_http_methods(["GET"])
def student_grade_composition(request):
    _user, _profile, student_id, school_name, error = _token_identity(request)
    if error is not None:
        return error
    course_key = str(request.GET.get("course_key") or "").strip()
    courses = list_grade_compositions(
        student_id, school_name, course_key=course_key,
    )
    if course_key and not courses:
        return _api_error(
            "course_not_claimed", "这门课没有你的认领记录。", 404,
        )
    return _api_json({
        "student_id": student_id,
        "school_name": school_name,
        "courses": courses,
    })
