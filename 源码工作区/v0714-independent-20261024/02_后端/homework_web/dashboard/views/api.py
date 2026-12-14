"""JSON 接口：教师端与学生端数据读取与提交。

由 ``dashboard/views.py`` 按职责拆分而来（v0.12.1 重构，函数体未改动）。
"""

import logging
import csv
import hashlib
import json
import os
import re
import sqlite3
import stat
import uuid
import zipfile
from contextlib import closing
from datetime import datetime, time, timedelta, timezone
from pathlib import Path, PurePosixPath
from urllib.parse import urlencode

from django.conf import settings
from django.contrib.auth import get_user_model, login
from django.contrib.auth.decorators import login_required
from django.contrib import messages
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.http import FileResponse, Http404, JsonResponse, HttpResponse
from django.http.request import RawPostDataException
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone as django_timezone
from django.utils.dateparse import parse_date, parse_datetime
from django.views.decorators.http import require_GET, require_POST

from accounts.models import Profile, role_for_user
from ..forms import AssignmentForm, TeacherFeedbackForm
from ..models import (Assignment, AssignmentVersion, BoardStudent, StudentGroup, StudentNotification,
                     TeacherFeedback)
from ..access import roles_required
from ..on_time_readonly import build_insights
from ..deadlines import effective_deadline, public_policy
from ..migration_health import dependency_status, migration_status
from .. import (audience, grading, logical_assignment, notifications as notification_center,
               plan_store, resubmit_store, schedule_ai, schedule_board, schedule_planner,
               schedule_store,
               student_view,
               versions as version_history, wizard)
from ..review_repository import (
    STATUS_LABELS,
    ReviewDataError,
    get_attachment,
    get_record,
    get_submission_record,
    list_submission_versions,
    list_latest_records,
    list_student_records,
    list_teacher_records,
    submission_ids_for_records,
)

logger = logging.getLogger(__name__)

from .common import (
    _composite_score,
    _ensure_assignment_snapshot,
    _json_body,
    _report_scope,
    _rule_snapshot,
    _wizard_payload,
    timezone_now,
)


@roles_required(Profile.Role.TEACHER, Profile.Role.ADMIN)
def teacher_api_analytics(request):
    from ..analytics import build_analytics

    payload = build_analytics(
        school_name=str(request.GET.get("school") or "").strip(),
        assignment_key=str(request.GET.get("assignment") or "").strip(),
        group_id=str(request.GET.get("group") or "").strip(),
    )
    from ..group_learning_analytics import build_group_learning_analytics
    payload["learning_groups"] = build_group_learning_analytics(
        request,
        selected_group_id=str(request.GET.get("group") or "").strip(),
    )
    return JsonResponse({"ok": True, "data": payload})


def _feedback_status(feedback: TeacherFeedback | None) -> str:
    return feedback.decision if feedback is not None else "none"


def _reviewer_display(feedback: TeacherFeedback | None) -> str:
    if feedback is None:
        return ""
    profile = getattr(feedback.reviewer, "profile", None)
    return str(getattr(profile, "student_name", "") or feedback.reviewer.get_full_name() or feedback.reviewer.get_username()).strip()


def _record_json(record, *, submission=None, feedback=None) -> dict:
    teacher_status = _feedback_status(feedback)
    teacher_note = feedback.comment if feedback is not None else ""
    teacher_updated_at = feedback.created_at.isoformat() if feedback is not None else ""
    teacher_reviewer = _reviewer_display(feedback)
    return {
        "submission_id": submission.submission_id if submission else str(record.id),
        "review_record_id": record.id,
        "version": submission.version if submission else 1,
        "student_id": record.student_id,
        "student_name": record.student_name,
        "school_name": record.school_name,
        "assignment_name": record.assignment_name,
        "assignment_key": record.assignment_key,
        "learning_day_key": record.learning_day_key,
        "learning_day_label": record.learning_day_label,
        "checked_at": record.checked_at,
        "updated_at": record.updated_at,
        "score": record.score,
        "max_score": record.max_score,
        # ==== v0.7.2 分数口径归一 begin ====
        # AI 原始分折算成百分制，与 teacher_score 同一量纲；
        # 保留上面的 score（原始分）不动，老前端继续可用。
        "score_percent": grading._score_of(record),
        # ==== v0.7.2 分数口径归一 end ====
        "self_check_status": record.status,
        "status_label": record.status_label,
        "teacher_status": teacher_status,
        "teacher_note": teacher_note,
        "teacher_updated_at": teacher_updated_at,
        "teacher_reviewer": teacher_reviewer,
        "teacher_score": feedback.teacher_score if feedback is not None else None,
        "ai_weight_percent": feedback.ai_weight_percent if feedback is not None else None,
        "final_score": feedback.final_score if feedback is not None else None,
    }


def _latest_feedback(record, submission_ids=()):
    from django.db.models import Q

    query = Q(review_record_id=record.id)
    if submission_ids:
        query |= Q(submission_id__in=tuple(submission_ids))
    return TeacherFeedback.objects.filter(query).select_related("reviewer").order_by("-created_at", "-id").first()


@require_GET
@roles_required(Profile.Role.TEACHER, Profile.Role.ADMIN)
def teacher_api_submissions(request):
    filters = {
        "school": str(request.GET.get("school") or "")[:120],
        "assignment": str(request.GET.get("assignment") or "")[:160],
        "student": str(request.GET.get("student") or "")[:80],
        "learning_day": str(request.GET.get("learning_day") or "")[:80],
        "status": str(request.GET.get("status") or ""),
    }
    try:
        page_size = min(100, max(1, int(request.GET.get("page_size", 50))))
    except (TypeError, ValueError):
        page_size = 50
    try:
        review_page = list_teacher_records(
            settings.REVIEW_DATABASE_PATH,
            filters=filters,
            page=request.GET.get("page", 1),
            per_page=page_size,
        )
        identities = submission_ids_for_records(
            settings.REVIEW_DATABASE_PATH,
            [record.id for record in review_page.records],
        )
    except ReviewDataError as error:
        return JsonResponse({"ok": False, "error": error.code}, status=503)

    items = []
    for record in review_page.records:
        submission = identities.get(record.id)
        feedback = _latest_feedback(record, [submission.submission_id] if submission else ())
        items.append(_record_json(record, submission=submission, feedback=feedback))
    return JsonResponse(
        {
            "ok": True,
            "items": items,
            "page": review_page.page_number,
            "page_size": page_size,
            "total": review_page.total_count,
            "total_pages": review_page.total_pages,
        }
    )


def _api_submission_or_404(submission_id: str):
    try:
        resolved = get_submission_record(settings.REVIEW_DATABASE_PATH, submission_id)
    except ReviewDataError as error:
        return None, None, JsonResponse({"ok": False, "error": error.code}, status=503)
    if resolved is None:
        return None, None, JsonResponse({"ok": False, "error": "submission_not_found"}, status=404)
    return resolved[0], resolved[1], None


@require_GET
@roles_required(Profile.Role.TEACHER, Profile.Role.ADMIN)
def teacher_api_submission_detail(request, submission_id):
    record, submission, error_response = _api_submission_or_404(submission_id)
    if error_response:
        return error_response
    versions = list_submission_versions(
        settings.REVIEW_DATABASE_PATH,
        school_name=record.school_name,
        assignment_key=record.assignment_key,
        student_id=record.student_id,
    ) if record.student_id else ()
    feedback = _latest_feedback(record, [item.submission_id for item in versions])
    payload = _record_json(record, submission=submission, feedback=feedback)
    payload.update(
        {
            "summary": record.summary,
            "ai_evidence": {
                "status": record.status,
                "score": record.score,
                "max_score": record.max_score,
                # ==== v0.7.2 分数口径归一 begin ====
                "percent": grading._score_of(record),
                # ==== v0.7.2 分数口径归一 end ====
                "summary": record.summary,
                "issues": list(record.issues),
            },
            "attachments": [
                {
                    "id": item.id,
                    "name": item.original_name,
                    "content_type": item.content_type,
                    "size_bytes": item.size_bytes,
                    "sha256": item.sha256,
                    "url": reverse("submission-attachment", args=(record.id, item.id)),
                }
                for item in record.attachments
            ],
            "feedback": (
                {
                    "decision": feedback.decision,
                    "comment": feedback.comment,
                    "reviewer": feedback.reviewer.get_username(),
                    "updated_at": feedback.created_at.isoformat(),
                    "teacher_score": feedback.teacher_score,
                    "ai_weight_percent": feedback.ai_weight_percent,
                    "final_score": feedback.final_score,
                }
                if feedback else None
            ),
        }
    )
    return JsonResponse({"ok": True, "submission": payload})


@require_GET
@roles_required(Profile.Role.TEACHER, Profile.Role.ADMIN)
def teacher_api_submission_versions(request, submission_id):
    record, _submission, error_response = _api_submission_or_404(submission_id)
    if error_response:
        return error_response
    versions = list_submission_versions(
        settings.REVIEW_DATABASE_PATH,
        school_name=record.school_name,
        assignment_key=record.assignment_key,
        student_id=record.student_id,
    ) if record.student_id else ()
    return JsonResponse(
        {
            "ok": True,
            "items": [
                {
                    "submission_id": item.submission_id,
                    "version": item.version,
                    "parent_submission_id": item.parent_submission_id,
                    "content_sha256": item.content_sha256,
                    "cloud_status": item.status,
                    "received_at": item.received_at,
                    "review_record_id": item.review_result_id,
                }
                for item in versions
            ],
        }
    )


@require_POST
@roles_required(Profile.Role.TEACHER, Profile.Role.ADMIN)
def teacher_api_submission_feedback(request, submission_id):
    record, submission, error_response = _api_submission_or_404(submission_id)
    if error_response:
        return error_response
    try:
        payload = json.loads(request.body or b"{}")
    except (TypeError, ValueError, json.JSONDecodeError):
        return JsonResponse({"ok": False, "error": "invalid_json"}, status=400)
    except RawPostDataException:
        # multipart 表单场景下 body 已被消费，按无 JSON 体处理
        return JsonResponse({"ok": False, "error": "invalid_json"}, status=400)
    if not isinstance(payload, dict):
        return JsonResponse({"ok": False, "error": "invalid_json"}, status=400)
    decision = str(payload.get("decision") or "").strip()
    comment = str(payload.get("comment") or "").strip()
    try:
        teacher_score = float(payload["teacher_score"]) if payload.get("teacher_score") not in (None, "") else None
        ai_weight_percent = int(payload.get("ai_weight_percent", 40))
    except (TypeError, ValueError):
        return JsonResponse({"ok": False, "error": "invalid_score"}, status=400)
    if teacher_score is not None and not 0 <= teacher_score <= 100:
        return JsonResponse({"ok": False, "error": "invalid_score"}, status=400)
    if not 0 <= ai_weight_percent <= 100:
        return JsonResponse({"ok": False, "error": "invalid_ai_weight"}, status=400)
    if decision not in {choice for choice, _label in TeacherFeedback.Decision.choices}:
        return JsonResponse({"ok": False, "error": "invalid_decision"}, status=400)
    if decision == TeacherFeedback.Decision.RETURNED and not comment:
        return JsonResponse({"ok": False, "error": "returned_comment_required"}, status=400)

    # ==== v0.6.0 退回补做 begin ====
    redo_deadline_at = None
    redo_note = str(payload.get("redo_note") or "").strip()
    try:
        redo_max_attempts = max(1, min(5, int(payload.get("redo_max_attempts") or 1)))
        extra_minutes = max(0, min(180, int(payload.get("answer_window_extra_minutes") or 0)))
    except (TypeError, ValueError):
        return JsonResponse({"ok": False, "error": "invalid_redo_settings"}, status=400)
    raw_deadline = str(payload.get("redo_deadline_at") or "").strip()
    if raw_deadline:
        redo_deadline_at = parse_datetime(raw_deadline)
        if redo_deadline_at is None:
            parsed_date = parse_date(raw_deadline)
            if parsed_date is not None:
                redo_deadline_at = datetime.combine(parsed_date, time(23, 59), tzinfo=timezone.utc)
        if redo_deadline_at is None:
            return JsonResponse({"ok": False, "error": "invalid_redo_deadline"}, status=400)
        if django_timezone.is_naive(redo_deadline_at):
            redo_deadline_at = django_timezone.make_aware(redo_deadline_at, timezone.utc)
    if decision == TeacherFeedback.Decision.RETURNED and redo_deadline_at is None:
        redo_deadline_at = django_timezone.now() + timedelta(days=3)
    # ==== v0.6.0 退回补做 end ====

    versions = list_submission_versions(
        settings.REVIEW_DATABASE_PATH,
        school_name=record.school_name,
        assignment_key=record.assignment_key,
        student_id=record.student_id,
    ) if record.student_id else ()
    current = versions[-1] if versions else submission
    current_version = current.version if current else 1
    try:
        expected_version = int(payload.get("expected_version"))
    except (TypeError, ValueError):
        return JsonResponse({"ok": False, "error": "expected_version_required"}, status=400)
    if expected_version != current_version:
        return JsonResponse(
            {"ok": False, "error": "version_conflict", "current_version": current_version},
            status=409,
        )

    with transaction.atomic():
        feedback = TeacherFeedback.objects.create(
            review_record_id=record.id,
            submission_id=current.submission_id if current else "",
            student_id=record.student_id,
            assignment_key=record.assignment_key,
            school_name=record.school_name,
            student_name=record.student_name,
            assignment_name=record.assignment_name,
            decision=decision,
            override_status=(
                "teacher_approved" if decision == TeacherFeedback.Decision.APPROVED
                else "returned_for_revision" if decision == TeacherFeedback.Decision.RETURNED
                else ""
            ),
            override_reason=comment,
            comment=comment,
            teacher_score=teacher_score,
            ai_weight_percent=ai_weight_percent,
            # ==== v0.7.2 分数口径归一 begin ====
            final_score=_composite_score(
                record.score, teacher_score, ai_weight_percent,
                max_score=record.max_score,
            ),
            # ==== v0.7.2 分数口径归一 end ====
            redo_allowed=decision == TeacherFeedback.Decision.RETURNED,
            redo_deadline_at=redo_deadline_at if decision == TeacherFeedback.Decision.RETURNED else None,
            redo_max_attempts=redo_max_attempts,
            redo_note=redo_note,
            answer_window_extra_minutes=extra_minutes,
            reviewer=request.user,
        )
    return JsonResponse(
        {
            "ok": True,
            "submission_id": current.submission_id if current else str(record.id),
            "submission_version": current_version,
            "version": current_version,
            "teacher_status": feedback.decision,
            "teacher_note": feedback.comment,
            "teacher_updated_at": feedback.created_at.isoformat(),
            "teacher_reviewer": _reviewer_display(feedback),
            "teacher_score": feedback.teacher_score,
            "ai_weight_percent": feedback.ai_weight_percent,
            "final_score": feedback.final_score,
            # ==== v0.6.0 退回补做 ====
            "redo_allowed": feedback.redo_allowed,
            "redo_deadline_at": feedback.redo_deadline_at.isoformat() if feedback.redo_deadline_at else "",
            "redo_max_attempts": feedback.redo_max_attempts,
            "redo_note": feedback.redo_note,
            "answer_window_extra_minutes": feedback.answer_window_extra_minutes,
            # Compatibility aliases for older teacher clients.
            "comment": feedback.comment,
            "updated_at": feedback.created_at.isoformat(),
        }
    )


def _student_rule_snapshot(snapshot: dict) -> dict:
    """Create a student-safe copy; immutable teacher snapshots stay untouched."""
    return student_view.student_rule_snapshot(snapshot)


def _resolve_student_scope(student_id: str, school_name: str = ""):
    """Read-only: resolve (school_name, class_name) for a student_id from review DB.

    Returns None when the student cannot be resolved (missing DB / missing
    student_id column / no row) — callers treat that as "no visible assignments".

    091 加法兜底：新身份（只有云端档案、没交过作业、老师没建 Profile）以前
    在这里恒返回 None，同校已发布作业也下发不到。现在 review_results 查不到
    时再查 student_cloud_profiles：请求带 school_name 时须同名同校才认；
    没带学校时同名档案须恰好只有一所学校才认（多校同名不猜）。老学生
    Profile / review_results 两条原路径的优先级与结果一字不动。
    """
    student_id = (student_id or "").strip()
    if not student_id:
        return None
    school_name = str(school_name or "").strip()
    if school_name:
        profile = Profile.objects.filter(
            role=Profile.Role.STUDENT,
            school_name=school_name,
            student_name=student_id,
            user__is_active=True,
        ).first()
        if profile is not None:
            return profile.school_name, ""
    path = Path(settings.REVIEW_DATABASE_PATH)
    if not path.is_file():
        return None
    try:
        uri = f"{path.resolve().as_uri()}?mode=ro"
        with closing(sqlite3.connect(uri, uri=True, timeout=1.0)) as conn:
            columns = {str(row[1]) for row in conn.execute("PRAGMA table_info(review_results)").fetchall()}
            if "student_id" in columns:
                class_expr = "class_name" if "class_name" in columns else "''"
                row = conn.execute(
                    f"""SELECT school_name, {class_expr} AS class_name
                        FROM review_results WHERE student_id = ?
                        ORDER BY updated_at DESC LIMIT 1""",
                    (student_id,),
                ).fetchone()
                if row is not None:
                    return str(row[0] or "").strip(), str(row[1] or "").strip()
            # 091：云端档案兜底（只读）。表/列缺失时静默回落 None，老库不受影响。
            profile_columns = {
                str(row[1])
                for row in conn.execute("PRAGMA table_info(student_cloud_profiles)").fetchall()
            }
            if {"student_name", "school_name"} <= profile_columns:
                if school_name:
                    cloud_row = conn.execute(
                        """SELECT school_name FROM student_cloud_profiles
                           WHERE student_name = ? AND school_name = ? LIMIT 1""",
                        (student_id, school_name),
                    ).fetchone()
                    if cloud_row is not None:
                        return str(cloud_row[0] or "").strip(), ""
                else:
                    cloud_rows = conn.execute(
                        """SELECT DISTINCT school_name FROM student_cloud_profiles
                           WHERE student_name = ?""",
                        (student_id,),
                    ).fetchall()
                    schools = {str(row[0] or "").strip() for row in cloud_rows if str(row[0] or "").strip()}
                    if len(schools) == 1:
                        return schools.pop(), ""
    except sqlite3.Error:
        return None
    return None


def _audience_tokens(audience: str) -> set:
    return {part.strip() for part in re.split(r"[,，、;；]+", audience or "") if part.strip()}


def _assignment_visible_to_student(assignment: Assignment, school_name: str, class_name: str, profile=None) -> bool:
    if not school_name or assignment.school_name.strip() != school_name:
        return False
    has_explicit_scope = (
        assignment.target_groups.filter(is_active=True).exists()
        or assignment.target_students.exists()
        or assignment.excluded_students.exists()
    )
    if has_explicit_scope:
        if profile is None:
            return False
        return audience.identity(profile) in audience.identities_for_assignment(assignment)
    # NOTE: never name this local variable `audience`; it would shadow the
    # module-level `audience` service used above and raise UnboundLocalError
    # for every explicitly-scoped assignment (regression fixed in sc-20261022-010).
    audience_text = (assignment.audience or "").strip()
    if not audience_text:
        return True
    if not class_name:
        # Current student cloud profiles are grouped by school + name and do
        # not yet carry a separate class field. In that mode, a published
        # assignment for the same school remains visible instead of silently
        # disappearing from every client.
        return True
    return class_name in _audience_tokens(audience_text)


def _assignment_is_open(assignment: Assignment) -> bool:
    now = timezone_now()
    return not ((assignment.opens_at and now < assignment.opens_at) or (assignment.deadline_at and now > assignment.deadline_at))


def _assignment_is_open_for(assignment: Assignment, school_name: str = "", student_name: str = "") -> bool:
    """学生视角的开放判定：用该学生的个人截止时间（有延期则以延期为准）。"""
    now = timezone_now()
    due = effective_deadline(assignment, school_name, student_name) if student_name else assignment.deadline_at
    return not ((assignment.opens_at and now < assignment.opens_at) or (due and now > due))


def _assignment_public_dict(assignment: Assignment, school_name: str = "", student_name: str = "") -> dict:
    # The API passes the whole snapshot through; unknown extra keys added later
    # are ignored by older clients (backward compatible by design).
    data = _student_rule_snapshot(_rule_snapshot(assignment))
    if student_name:
        # 个人截止时间覆盖 deadline_at，并补 deadline_source/default_deadline_at。
        data.update(public_policy(assignment, school_name, student_name))
    return data


def _api_error(code: str, message: str, status: int):
    return JsonResponse({"error": {"code": code, "message": message}}, status=status)


def _api_json(data, **kwargs):
    """下发含中文的作业包时不要转义成 \\uXXXX。

    Django 的 JsonResponse 默认 ``ensure_ascii=True``，每个中文字符会变成
    ``\\u4e2d`` 六个字节。线上两条 25 万字符的作业因此从 1.35MB 膨胀到 2.56MB，
    学生端弱网下载超过前端 30 秒上限就报「操作等待超时」，提交面板整块读不出来。
    改成直接输出 UTF-8 后体积降到约一半，客户端 ``json.loads`` 解析结果完全一致。
    """
    kwargs.setdefault("json_dumps_params", {"ensure_ascii": False})
    kwargs.setdefault("content_type", "application/json; charset=utf-8")
    return JsonResponse(data, **kwargs)


def api_assignment_list(request):
    student_id = str(request.GET.get("student_id") or "").strip()
    school_name = str(request.GET.get("school_name") or "").strip()
    if not student_id:
        return _api_error("missing_student_id", "缺少 student_id 参数。", 400)
    scope = _resolve_student_scope(student_id, school_name)
    if scope is None:
        return JsonResponse({"student_id": student_id, "assignments": []})
    school_name, class_name = scope
    profile = Profile.objects.filter(role=Profile.Role.STUDENT, school_name=school_name, student_name=student_id, user__is_active=True).first()
    items = [
        _assignment_public_dict(assignment, school_name, student_id)
        for assignment in Assignment.objects.filter(status=Assignment.Status.PUBLISHED).order_by("-priority", "deadline_at", "-updated_at")
        if _assignment_visible_to_student(assignment, school_name, class_name, profile) and _assignment_is_open_for(assignment, school_name, student_id)
    ]
    return _api_json({"student_id": student_id, "assignments": items})


def api_assignment_detail(request, assignment_id):
    student_id = str(request.GET.get("student_id") or "").strip()
    school_name = str(request.GET.get("school_name") or "").strip()
    if not student_id:
        return _api_error("missing_student_id", "缺少 student_id 参数。", 400)
    assignment = Assignment.objects.filter(assignment_id=assignment_id).first()
    scope = _resolve_student_scope(student_id, school_name)
    profile = Profile.objects.filter(role=Profile.Role.STUDENT, school_name=scope[0], student_name=student_id, user__is_active=True).first() if scope else None
    if (
        assignment is None
        or scope is None
        or assignment.status != Assignment.Status.PUBLISHED
        or not _assignment_visible_to_student(assignment, scope[0], scope[1], profile)
        or not _assignment_is_open_for(assignment, scope[0], student_id)
    ):
        return _api_error("assignment_not_found", "作业不存在、未发布或不在你的班级范围。", 404)
    return _api_json(_assignment_public_dict(assignment, scope[0], student_id))


def api_assignment_version(request, assignment_id, task_version):
    student_id = str(request.GET.get("student_id") or "").strip()
    school_name = str(request.GET.get("school_name") or "").strip()
    if not student_id:
        return _api_error("missing_student_id", "缺少 student_id 参数。", 400)
    assignment = Assignment.objects.filter(assignment_id=assignment_id).first()
    scope = _resolve_student_scope(student_id, school_name)
    profile = Profile.objects.filter(role=Profile.Role.STUDENT, school_name=scope[0], student_name=student_id, user__is_active=True).first() if scope else None
    if assignment is None or scope is None or not _assignment_visible_to_student(assignment, scope[0], scope[1], profile):
        return _api_error("assignment_not_found", "作业不存在或不在你的班级范围。", 404)
    # Historical snapshots stay readable even after the assignment is closed, so
    # students reviewing old submissions can still inspect the rule version used.
    version = AssignmentVersion.objects.filter(
        assignment=assignment, task_version=int(task_version)
    ).first()
    if version is None:
        return _api_error("unknown_version", "该作业不存在此任务版本快照。", 404)
    return _api_json(_student_rule_snapshot(version.snapshot))


@require_GET
@roles_required(Profile.Role.TEACHER, Profile.Role.ADMIN)
def api_assignment_insights(request):
    """只读按时率洞察（M4 SC-04a）：教师端按时率页面取数用。

    只做加法：新视图 + 新路由，不动既有接口/路由/输出口径；底层只读层见
    ``dashboard/on_time_readonly.py``（七条口径见该文件头注释）。
    参数：school_name（可选）、assignment_title（必填）、student_name（可选）。
    同名不同校、或同一作业名对应多份课程档案/多个截止时间时，返回
    ``{"ok": false, "error": "needs_manual_match", ...}``，不合并。
    """
    school_name = str(request.GET.get("school_name") or "").strip()
    assignment_title = str(request.GET.get("assignment_title") or "").strip()
    student_name = str(request.GET.get("student_name") or "").strip()
    try:
        payload = build_insights(school_name, assignment_title, student_name)
    except ValueError as exc:
        code = str(exc)
        if code == "missing_assignment_title":
            return _api_error("missing_assignment_title", "缺少 assignment_title 参数。", 400)
        return _api_error("invalid_params", "参数非法。", 400)
    if payload.get("error") == "review_store_unavailable":
        return _api_json(payload, status=503)
    return _api_json(payload)


@require_GET
@roles_required(Profile.Role.TEACHER, Profile.Role.ADMIN)
def teacher_api_wizard_coverage(request):
    """目标学生覆盖面：每改一次勾选就调一次。"""
    payload = wizard.normalize(request.GET)
    result = wizard.coverage(payload)
    result["ok"] = True
    return JsonResponse(result)


@require_POST
@roles_required(Profile.Role.TEACHER, Profile.Role.ADMIN)
def teacher_api_wizard_preview(request):
    """学生视角预览：脱敏后的实际下发内容 + 风险提醒。"""
    try:
        payload = _wizard_payload(request)
    except ValueError as exc:
        return JsonResponse({"ok": False, "error": str(exc)}, status=400)
    checked = wizard.validate(payload)
    preview = student_view.build_preview(payload=payload, scope=checked["scope"])
    return JsonResponse({"ok": True, "valid": checked["ok"], "errors": checked["errors"], "preview": preview})


@require_POST
@roles_required(Profile.Role.TEACHER, Profile.Role.ADMIN)
def teacher_api_wizard_submit(request):
    try:
        payload = _wizard_payload(request)
    except ValueError as exc:
        return JsonResponse({"ok": False, "error": str(exc)}, status=400)
    checked = wizard.validate(payload)
    if not checked["ok"]:
        return JsonResponse({"ok": False, "error": "invalid_payload", "errors": checked["errors"]}, status=400)
    assignment = None
    body = _json_body(request)
    raw_id = str(payload.get("assignment_id") or body.get("assignment_id") or "").strip()
    if raw_id.isdigit():
        assignment = Assignment.objects.filter(pk=int(raw_id)).first()
    saved = wizard.save_assignment(payload, user=request.user, assignment=assignment)
    if saved.status == Assignment.Status.PUBLISHED:
        _ensure_assignment_snapshot(saved, created_by=request.user)
    return JsonResponse({
        "ok": True,
        "assignment_id": saved.assignment_id,
        "pk": saved.pk,
        "title": saved.title,
        "status": saved.status,
        "task_version": saved.task_version,
        "scope": saved.publish_scope,
    })


@require_POST
@roles_required(Profile.Role.TEACHER, Profile.Role.ADMIN)
def teacher_api_notifications_send(request):
    payload = _json_body(request)
    if not payload:
        payload = {key: request.POST.get(key) for key in request.POST}
        payload["selected_keys"] = request.POST.getlist("selected_keys")
        payload["group_ids"] = request.POST.getlist("group_ids")
    result = notification_center.send(
        assignment_key=str(payload.get("assignment") or "").strip(),
        message=str(payload.get("message") or "").strip(),
        audience_type=str(payload.get("audience_type") or notification_center.AUDIENCE_MISSING).strip(),
        selected_keys=payload.get("selected_keys") or [],
        group_ids=payload.get("group_ids") or [],
        user=request.user,
    )
    if result.get("ok"):
        # SC-01b：发通知成功记一条操作日志。
        from ..admin_audit import log_admin_action

        log_admin_action(
            operator=request.user,
            action="send_notification",
            target_label=f"通知：{str(payload.get('assignment') or '').strip()}",
            reason="",
            detail={
                "assignment": str(payload.get("assignment") or "").strip(),
                "created": result.get("created"),
                "skipped": result.get("skipped"),
            },
            request=request,
        )
    status = 200 if result.get("ok") else 400
    return JsonResponse(result, status=status)


@require_GET
@roles_required(Profile.Role.TEACHER, Profile.Role.ADMIN)
def teacher_api_versions(request, assignment_id):
    assignment = get_object_or_404(Assignment, pk=assignment_id)
    return JsonResponse({"ok": True, "data": version_history.build_history(assignment)})


@require_POST
@roles_required(Profile.Role.TEACHER, Profile.Role.ADMIN)
def teacher_api_version_restore(request, assignment_id, task_version):
    assignment = get_object_or_404(Assignment, pk=assignment_id)
    payload = _json_body(request)
    result = version_history.restore(
        assignment, task_version, user=request.user,
        reason=str(payload.get("reason") or "").strip(),
    )
    if not result["ok"]:
        return JsonResponse(result, status=400)
    _ensure_assignment_snapshot(
        assignment,
        created_by=request.user,
        change_reason=result.get("reason") or f"从 v{result['restored_from']} 恢复",
    )
    return JsonResponse(result)


@require_GET
@roles_required(Profile.Role.TEACHER, Profile.Role.ADMIN)
def teacher_api_reports(request):
    from .. import reports as teaching_reports

    return JsonResponse({"ok": True, "data": teaching_reports.build_reports(**_report_scope(request))})


@require_POST
@roles_required(Profile.Role.TEACHER, Profile.Role.ADMIN)
def teacher_api_reports_reassign(request):
    """按薄弱点补发任务。

    安全约束：**只允许发给该薄弱点真实涉及的学生**。前端传来的学生名单会
    与重新计算出的候选名单取交集，交集为空就拒绝——不能因为改一个请求体
    就把作业发给不相干的学生。
    """
    from .. import reports as teaching_reports

    body = _json_body(request)
    topic = str(body.get("topic") or "").strip()
    if not topic:
        return JsonResponse({"ok": False, "error": {"code": "INVALID_PAYLOAD", "message": "请选择要补发的薄弱点。"}}, status=400)

    scope = {
        "school_name": str(body.get("school") or "").strip(),
        "assignment_key": str(body.get("assignment") or "").strip(),
        "group_id": str(body.get("group") or "").strip(),
    }
    payload = teaching_reports.build_reports(**scope)
    candidate = next((item for item in payload["reassign"] if item["topic"] == topic), None)
    if candidate is None:
        return JsonResponse({
            "ok": False,
            "error": {"code": "TOPIC_NOT_FOUND", "message": "没有找到这个薄弱点，或涉及学生不足 2 人，无法补发。"},
        }, status=400)

    allowed = {(item["school"], item["name"]) for item in candidate["students"]}
    requested = body.get("student_keys")
    if isinstance(requested, list) and requested:
        wanted = set()
        for raw in requested:
            text = str(raw or "")
            if "|||" not in text:
                continue
            school, _, name = text.partition("|||")
            wanted.add((school.strip(), name.strip()))
        allowed &= wanted
    if not allowed:
        return JsonResponse({
            "ok": False,
            "error": {"code": "NO_TARGET", "message": "选中的学生都不在这个薄弱点的候选范围内。"},
        }, status=400)

    # [exclusions] 薄弱点候选名单：被排除者不进候选。
    from dashboard.exclusions import is_excluded as _is_excluded

    profiles = [
        profile for profile in Profile.objects.filter(
            role=Profile.Role.STUDENT, user__is_active=True,
            school_name__in=sorted({item[0] for item in allowed}),
        ).select_related("user")
        if ((profile.school_name or "").strip(), (profile.student_name or "").strip()) in allowed
        and not _is_excluded(profile.school_name, profile.student_name)
    ]
    if not profiles:
        return JsonResponse({
            "ok": False,
            "error": {"code": "NO_TARGET", "message": "这些学生已经不在读，无法补发。"},
        }, status=400)

    school_name = str(body.get("school_name") or "").strip() or profiles[0].school_name or ""
    if not school_name:
        return JsonResponse({
            "ok": False,
            "error": {"code": "MISSING_SCHOOL", "message": "补发作业必须指定学校，请先在上方筛选学校。"},
        }, status=400)

    base = Assignment.objects.filter(assignment_id=scope["assignment_key"]).first() if scope["assignment_key"] else None
    title = str(body.get("title") or "").strip() or candidate["suggested_title"]
    instructions = str(body.get("instructions") or "").strip() or candidate["suggested_instructions"]
    publish = bool(body.get("publish"))
    now = django_timezone.now()
    markdown = (
        f"# {title}\n\n"
        f"## 本次要解决的问题\n\n- {topic}\n\n"
        f"## 要求\n\n"
        f"1. 翻回上一次作业，找到老师标出这个问题的位置，逐条对照。\n"
        f"2. 按评语把每一处都改掉，改完自己先检查一遍再提交。\n"
        f"3. 提交后对照老师反馈，确认这一次是否真的改对了。\n"
    )
    new_payload = wizard.normalize(
        {
            "title": title,
            "school_name": school_name,
            "audience": "薄弱点补发",
            "priority": Assignment.Priority.NORMAL,
            "status": Assignment.Status.PUBLISHED if publish else Assignment.Status.DRAFT,
            "instructions": instructions,
            "source_markdown": markdown,
            "source_filename": "weak-point-reassign.md",
            "rubric_version": base.rubric_version if base else "v1",
            "self_check_pass_score": base.self_check_pass_score if base else 70,
            "min_learning_seconds": base.min_learning_seconds if base else 0,
            "answer_minutes": 20,
            "opens_at": now.strftime("%Y-%m-%dT%H:%M"),
            "deadline_at": (now + timedelta(days=7)).strftime("%Y-%m-%dT%H:%M"),
        },
        lists={
            "student_ids": [str(profile.pk) for profile in profiles],
            "group_ids": [],
            "exclude_ids": [],
            "required_videos": [],
        },
    )
    check = wizard.validate(new_payload)
    if not check["ok"]:
        return JsonResponse({"ok": False, "error": {"code": "VALIDATION_FAILED", "message": "补发作业校验未通过。", "detail": check["errors"]}}, status=400)

    with transaction.atomic():
        assignment = wizard.save_assignment(new_payload, user=request.user)
        _ensure_assignment_snapshot(
            assignment, created_by=request.user,
            change_reason=f"按薄弱点「{topic}」补发",
        )

    return JsonResponse({
        "ok": True,
        "data": {
            "assignment_key": assignment.assignment_id,
            "title": assignment.title,
            "status": assignment.get_status_display(),
            "topic": topic,
            "target_count": len(profiles),
            "students": [
                {"school": profile.school_name, "name": profile.student_name} for profile in profiles[:60]
            ],
            "manage_url": reverse("teacher-assignments"),
        },
    })


@require_GET
@roles_required(Profile.Role.TEACHER, Profile.Role.ADMIN)
def teacher_api_grading_queue(request):
    data = grading.build_queue(
        assignment_key=str(request.GET.get("assignment") or "").strip(),
        school_name=str(request.GET.get("school") or "").strip(),
        student=str(request.GET.get("student") or "").strip(),
        state=str(request.GET.get("state") or "pending").strip(),
        group_id=str(request.GET.get("group") or "").strip(),
        page=request.GET.get("page", 1),
        page_size=request.GET.get("page_size", 50),
    )
    return JsonResponse(data)


@require_POST
@roles_required(Profile.Role.TEACHER, Profile.Role.ADMIN)
def teacher_api_grading_batch(request):
    payload = _json_body(request)
    ids = payload.get("submission_ids") or []
    if isinstance(ids, str):
        ids = [item for item in ids.split(",") if item.strip()]
    result = grading.batch_decide(submission_ids=ids, payload=payload, user=request.user)
    if result.get("ok"):
        # SC-01b：批量评分成功记一条操作日志。
        from ..admin_audit import log_admin_action

        log_admin_action(
            operator=request.user,
            action="batch_grading",
            target_label=f"批量评分：{result.get('succeeded', 0)} 份提交",
            reason="",
            detail={"succeeded": result.get("succeeded"), "failed": result.get("failed")},
            request=request,
        )
    status = 200 if result.get("ok") else 400
    return JsonResponse(result, status=status)


@require_POST
@roles_required(Profile.Role.TEACHER, Profile.Role.ADMIN)
def teacher_api_grading_remind(request):
    payload = _json_body(request)
    ids = payload.get("submission_ids") or []
    if isinstance(ids, str):
        ids = [item for item in ids.split(",") if item.strip()]
    result = grading.bulk_reminder(
        submission_ids=ids,
        message=str(payload.get("message") or "").strip(),
        user=request.user,
    )
    if result.get("ok"):
        # SC-01b：批量提醒成功记一条操作日志（与发通知同一类）。
        from ..admin_audit import log_admin_action

        log_admin_action(
            operator=request.user,
            action="send_notification",
            target_label=f"批量提醒：{result.get('sent', 0)} 人",
            reason="",
            detail={"sent": result.get("sent")},
            request=request,
        )
    status = 200 if result.get("ok") else 400
    return JsonResponse(result, status=status)
