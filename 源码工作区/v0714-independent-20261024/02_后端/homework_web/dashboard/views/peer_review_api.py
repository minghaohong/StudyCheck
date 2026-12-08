# -*- coding: utf-8 -*-
"""生生互评接口（0.15.0 L5 新增）：配置 / 分配 / 我的互评 / 提交互评 /
教师参考视图，只新增。

- 教师端（配置、分配、参考视图）：会话登录 + ``roles_required``
  （教师/管理员），与 ``teacher_api_*`` 同款；未登录 302、非教师 403。
- 学生端（我的互评、提交互评）：DeviceToken 鉴权，复用
  ``library_api._token_identity``（与 L4 笔记接口同一套）：无令牌 /
  令牌无效 → 401，令牌非学生 → 403，身份不一致 → 403。
- 匿名性：学生侧一律不返回被评人姓名/标识；教师侧参考视图才展示真名。
- 终审不动：互评分只写 ``PeerReviewAssignment`` 本表，``TeacherFeedback``
  的终审字段与流程一点不动；教师仍可在原有终审入口改分。
- 标旗：提交时若已有终审分即按阈值标 flag；终审在互评之后才出时，
  教师参考视图读取时按同一规则刷新本表 flag（只写本表，不碰终审流程）。
"""
from __future__ import annotations

from django.db import transaction
from django.utils import timezone
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_GET, require_POST

from accounts.models import Profile
from .. import rubric
from ..access import roles_required
from ..models import Assignment, PeerReviewAssignment, PeerReviewConfig
from ..peer_review import (
    DEFAULT_FLAG_THRESHOLD,
    DEFAULT_REVIEWS_PER_STUDENT,
    MAX_REVIEWS_PER_STUDENT,
    allocate_reviews,
    compute_peer_percent,
    flag_for,
    latest_teacher_score,
    list_submitters,
)
from ..review_repository import ReviewDataError
from .api import _api_error, _api_json
from .common import _json_body, timezone_now
from .library_api import _token_identity

MAX_COMMENT_LENGTH = 2000


def _parse_int(raw, *, default=None):
    if raw is None or str(raw).strip() == "":
        return default
    try:
        return int(str(raw).strip())
    except (TypeError, ValueError):
        return None


def _config_dict(config: PeerReviewConfig) -> dict:
    return {
        "assignment_id": config.assignment.assignment_id,
        "assignment_title": config.assignment.title,
        "enabled": config.enabled,
        "reviews_per_student": config.reviews_per_student,
        "flag_threshold": config.flag_threshold,
        "allocated_at": config.allocated_at.isoformat() if config.allocated_at else None,
    }


def _my_review_dict(row: PeerReviewAssignment) -> dict:
    """学生侧：不含被评人任何身份信息。"""
    assignment = row.config.assignment
    return {
        "review_id": row.id,
        "assignment_id": assignment.assignment_id,
        "assignment_title": assignment.title,
        "target_review_record_id": row.target_review_record_id,
        "status": row.status,
        "status_label": row.get_status_display(),
        "rubric": rubric.normalize_rubric(assignment.rubric),
        "rubric_scores": row.rubric_scores or [],
        "peer_score_percent": row.peer_score_percent,
        "comment": row.comment or "",
        "submitted_at": row.submitted_at.isoformat() if row.submitted_at else None,
        "created_at": row.created_at.isoformat() if row.created_at else None,
    }


def _peer_review_dict(row: PeerReviewAssignment) -> dict:
    """教师侧单条互评：含互评人真名与分项摘要。"""
    return {
        "review_id": row.id,
        "reviewer_student_id": row.reviewer_student_id,
        "reviewer_school_name": row.reviewer_school_name,
        "status": row.status,
        "rubric_scores": row.rubric_scores or [],
        "rubric_summary": rubric.summarize(row.rubric_scores or []),
        "peer_score_percent": row.peer_score_percent,
        "comment": row.comment or "",
        "flagged": row.flagged,
        "flag_reason": row.flag_reason or "",
        "submitted_at": row.submitted_at.isoformat() if row.submitted_at else None,
    }


# ---------------------------------------------------------------------------
# POST /api/teacher/peer-review/config — 教师设为互评作业（新建/更新配置）
# ---------------------------------------------------------------------------

@require_POST
@roles_required(Profile.Role.TEACHER, Profile.Role.ADMIN)
def set_config(request):
    body = _json_body(request)
    assignment_id = str(body.get("assignment_id") or "").strip()
    assignment = Assignment.objects.filter(assignment_id=assignment_id).first()
    if assignment is None:
        return _api_error("assignment_not_found", "作业不存在。", 404)
    enabled = body.get("enabled", True)
    if not isinstance(enabled, bool):
        return _api_error("invalid_enabled", "enabled 必须是 true/false。", 400)
    reviews_per_student = _parse_int(body.get("reviews_per_student"), default=DEFAULT_REVIEWS_PER_STUDENT)
    if reviews_per_student is None or not 1 <= reviews_per_student <= MAX_REVIEWS_PER_STUDENT:
        return _api_error("invalid_reviews_per_student", "每人评几份必须是 1 到 10 的整数。", 400)
    flag_threshold = _parse_int(body.get("flag_threshold"), default=DEFAULT_FLAG_THRESHOLD)
    if flag_threshold is None or not 0 <= flag_threshold <= 100:
        return _api_error("invalid_flag_threshold", "标旗阈值必须是 0 到 100 的整数。", 400)
    config, _created = PeerReviewConfig.objects.update_or_create(
        assignment=assignment,
        defaults={
            "enabled": enabled,
            "reviews_per_student": reviews_per_student,
            "flag_threshold": flag_threshold,
        },
    )
    return _api_json(_config_dict(config))


# ---------------------------------------------------------------------------
# POST /api/teacher/peer-review/allocate — 截止后触发同组循环分配
# ---------------------------------------------------------------------------

@require_POST
@roles_required(Profile.Role.TEACHER, Profile.Role.ADMIN)
def allocate(request):
    body = _json_body(request)
    assignment_id = str(body.get("assignment_id") or "").strip()
    assignment = Assignment.objects.filter(assignment_id=assignment_id).first()
    if assignment is None:
        return _api_error("assignment_not_found", "作业不存在。", 404)
    config = PeerReviewConfig.objects.filter(assignment=assignment).first()
    if config is None:
        return _api_error("peer_review_not_configured", "该作业未设为互评作业，请先创建互评配置。", 404)
    if not config.enabled:
        return _api_error("peer_review_disabled", "该作业的互评已关闭。", 409)
    if assignment.deadline_at is None:
        return _api_error("missing_deadline", "该作业未设提交截止时间，无法在截止后分配互评。", 409)
    now = timezone_now()
    if now <= assignment.deadline_at:
        return _api_error(
            "deadline_not_reached",
            "提交尚未截止（截止时间 %s），截止后才能分配互评。" % assignment.deadline_at.isoformat(),
            409,
        )
    try:
        result = allocate_reviews(config=config, user=request.user)
    except ReviewDataError:
        return _api_error("review_store_unavailable", "评审数据暂时不可用，无法确认已提交名单，请稍后再试。", 503)
    data = _config_dict(config)
    data.update(result)
    return _api_json(data)


# ---------------------------------------------------------------------------
# GET /api/peer-review/my-reviews/ — 我的互评（学生，DeviceToken 鉴权）
# ---------------------------------------------------------------------------

@require_GET
def my_reviews(request):
    _user, _profile, student_id, school_name, error = _token_identity(request)
    if error is not None:
        return error
    rows = (
        PeerReviewAssignment.objects.filter(
            reviewer_student_id=student_id, reviewer_school_name=school_name,
        )
        .select_related("config", "config__assignment")
        .order_by("-created_at", "-id")
    )
    status = str(request.GET.get("status") or "").strip()
    if status in {choice for choice, _label in PeerReviewAssignment.Status.choices}:
        rows = rows.filter(status=status)
    return _api_json({
        "student_id": student_id,
        "school_name": school_name,
        "reviews": [_my_review_dict(row) for row in rows],
    })


# ---------------------------------------------------------------------------
# POST /api/peer-review/<review_id>/submit — 提交互评（学生，DeviceToken 鉴权）
# ---------------------------------------------------------------------------

@csrf_exempt
@require_POST
def submit_review(request, review_id: int):
    _user, _profile, student_id, school_name, error = _token_identity(request)
    if error is not None:
        return error
    row = PeerReviewAssignment.objects.filter(
        id=review_id, reviewer_student_id=student_id, reviewer_school_name=school_name,
    ).select_related("config", "config__assignment").first()
    if row is None:
        return _api_error("peer_review_not_found", "该互评任务不存在。", 404)
    if row.status != PeerReviewAssignment.Status.PENDING:
        return _api_error("already_submitted", "该互评已提交，不能重复提交。", 409)
    body = _json_body(request)
    comment = str(body.get("comment") or "").strip()
    if not comment:
        return _api_error("empty_comment", "互评评语不能为空。", 400)
    if len(comment) > MAX_COMMENT_LENGTH:
        return _api_error("comment_too_long", "互评评语最多 2000 字。", 400)
    percent, normalized, error_code = compute_peer_percent(
        assignment=row.config.assignment,
        rubric_scores=body.get("rubric_scores"),
        score=body.get("score"),
    )
    if error_code is not None:
        messages = {
            "invalid_rubric_scores": "分项得分须与作业量表一一对应、每项在 0 到满分之间。",
            "missing_score": "该作业无量表，请直接交 0–100 的总分。",
            "invalid_score": "总分必须是 0 到 100 的数字。",
        }
        return _api_error(error_code, messages[error_code], 400)
    teacher_score = latest_teacher_score(
        review_record_id=row.target_review_record_id,
        submission_id=row.target_submission_id,
    )
    flagged, flag_reason = flag_for(percent, teacher_score, row.config.flag_threshold)
    with transaction.atomic():
        row.status = PeerReviewAssignment.Status.SUBMITTED
        row.rubric_scores = normalized
        row.peer_score_percent = percent
        row.comment = comment
        row.flagged = flagged
        row.flag_reason = flag_reason
        row.submitted_at = timezone_now()
        row.save(update_fields=[
            "status", "rubric_scores", "peer_score_percent", "comment",
            "flagged", "flag_reason", "submitted_at", "updated_at",
        ])
    return _api_json(_my_review_dict(row))


# ---------------------------------------------------------------------------
# GET /api/teacher/peer-review/<assignment_id>/ — 教师参考视图
# ---------------------------------------------------------------------------

@require_GET
@roles_required(Profile.Role.TEACHER, Profile.Role.ADMIN)
def teacher_reference(request, assignment_id: str):
    assignment = Assignment.objects.filter(assignment_id=assignment_id).first()
    if assignment is None:
        return _api_error("assignment_not_found", "作业不存在。", 404)
    config = PeerReviewConfig.objects.filter(assignment=assignment).first()
    if config is None:
        return _api_error("peer_review_not_configured", "该作业未设为互评作业。", 404)
    try:
        submitters = list_submitters(assignment)
    except ReviewDataError:
        return _api_error("review_store_unavailable", "评审数据暂时不可用，无法确认已提交名单，请稍后再试。", 503)
    rows = list(
        PeerReviewAssignment.objects.filter(config=config)
        .select_related("config")
        .order_by("target_school_name", "target_student_id", "-created_at", "-id")
    )
    by_target: dict[int, list[PeerReviewAssignment]] = {}
    for row in rows:
        by_target.setdefault(row.target_review_record_id, []).append(row)
    items = []
    flagged_count = 0
    reviewed_count = 0
    with transaction.atomic():
        for submitter in submitters:
            record_id = submitter["review_record_id"]
            reviews = by_target.get(record_id, [])
            teacher_score = latest_teacher_score(
                review_record_id=record_id,
                submission_id=submitter["submission_id"],
            )
            peer_items = []
            submitted_here = False
            for row in reviews:
                if row.status == PeerReviewAssignment.Status.SUBMITTED:
                    submitted_here = True
                    live_flagged, live_reason = flag_for(
                        row.peer_score_percent, teacher_score, config.flag_threshold,
                    )
                    if live_flagged != row.flagged:
                        row.flagged = live_flagged
                        row.flag_reason = live_reason
                        row.save(update_fields=["flagged", "flag_reason", "updated_at"])
                peer_items.append(_peer_review_dict(row))
                if row.flagged:
                    flagged_count += 1
            if submitted_here:
                reviewed_count += 1
            items.append({
                "review_record_id": record_id,
                "submission_id": submitter["submission_id"],
                "student_id": submitter["student_id"],
                "school_name": submitter["school_name"],
                "teacher_score": teacher_score,
                "peer_reviews": peer_items,
            })
    return _api_json({
        "assignment_id": assignment.assignment_id,
        "assignment_title": assignment.title,
        "config": _config_dict(config),
        "total_submitters": len(submitters),
        "reviewed_submitters": reviewed_count,
        "flagged_reviews": flagged_count,
        "submissions": items,
    })
