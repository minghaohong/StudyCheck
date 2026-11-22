"""共用工具：身份归一、记录序列化、作业规则快照等。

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

from ..selectors import (
    day_sort_key as _day_sort_key,
    identity_key as _identity_key,
    scope_students_for_assignment as _scope_students_for_assignment,
    teacher_operations_context as _teacher_operations_context,
)


def _composite_score(ai_score, teacher_score, ai_weight_percent, *, max_score=None):
    # 与 grading._composite 同一套算法：直接委托，避免两边各写一份后漂移
    # （曾出现列表页与批量评分页对同一提交显示不同最终分的问题）。
    # ==== v0.7.2 分数口径归一 begin ====
    # max_score 透传给 grading._composite，由它把 AI 原始分折算成百分制；
    # 这里不做二次归一，避免重复折算。
    result = grading._composite(ai_score, teacher_score, ai_weight_percent, max_score=max_score)
    # ==== v0.7.2 分数口径归一 end ====
    return result


def _require_record_access(user, record) -> None:
    role = role_for_user(user)
    if role == Profile.Role.STUDENT:
        profile = user.profile
        if (
            record.school_name != profile.school_name.strip()
            or record.student_name != profile.student_name.strip()
        ):
            raise PermissionDenied
    elif role not in {Profile.Role.TEACHER, Profile.Role.ADMIN}:
        raise PermissionDenied


def _iso(value):
    return value.isoformat() if value else None


def _rule_snapshot(assignment: Assignment) -> dict:
    """Full, frozen rule set for one task_version of an assignment."""
    return {
        "assignment_id": assignment.assignment_id,
        "title": assignment.title,
        "school_name": assignment.school_name,
        "audience": assignment.audience,
        "groups": [{"id": group.id, "name": group.name} for group in assignment.target_groups.filter(is_active=True)],
        "task_version": assignment.task_version,
        "rubric_version": assignment.rubric_version,
        "instructions": assignment.instructions,
        "required_videos": assignment.required_videos,
        "min_learning_seconds": assignment.min_learning_seconds,
        "self_check_pass_score": assignment.self_check_pass_score,
        "fields_schema": assignment.fields_schema,
        "rubric": assignment.rubric,
        "source_markdown": assignment.source_markdown,
        "source_filename": assignment.source_filename,
        "source_sha256": assignment.source_sha256,
        "opens_at": _iso(assignment.opens_at),
        "deadline_at": _iso(assignment.deadline_at),
        "status": assignment.status,
        "priority": assignment.priority,
        "priority_label": assignment.get_priority_display(),
    }


_PRIVATE_ANSWER_HEADING = student_view.PRIVATE_ANSWER_HEADING


_INLINE_ANSWER = student_view.INLINE_ANSWER


def _student_markdown(markdown: str) -> str:
    """Remove teacher-only answers while retaining the student task structure."""
    return student_view.student_markdown(markdown)


def _ensure_assignment_snapshot(assignment: Assignment, created_by=None, change_reason: str = "") -> AssignmentVersion:
    """Record (idempotently) the current rule set under the assignment's task_version."""
    # ==== v0.7.2 版本恢复修正 begin ====
    # 该 task_version 的快照行可能**已经存在**：同一版本重复发布、向导保存、
    # 以及版本恢复之后（restore 已经落了一行）。旧的 get_or_create(..., defaults)
    # 在这种情况下会整体丢弃 defaults，留下"版本号跳了、快照/原因/操作人还是旧的"
    # 脏记录。这里改成「命中就按现值刷新，已经一致就早退」。
    live = _rule_snapshot(assignment)
    existing = AssignmentVersion.objects.filter(
        assignment=assignment, task_version=assignment.task_version
    ).first()

    if existing is not None:
        # 归一后比较：时间按 UTC 归一、缺摘要键按正文补算，不能拿裸 dict 比
        # （历史快照的时间有三种时区形态）。同时**不做身份字段替换**，
        # 否则"状态 draft→published"这类差异会被抹平、快照永远刷不到最新状态。
        normalized_existing = version_history.normalize_snapshot(existing.snapshot)
        normalized_live = version_history.normalize_snapshot(live)
        if normalized_existing == normalized_live:
            # 快照已经准确描述当前状态：不写库，change_reason / created_by /
            # created_at 全部保持原样，重复调用天然幂等。
            return existing

        # 快照要全量刷新成现值；身份字段（如发布路径的 status draft→published）
        # 也必须写进去，否则学生端按版本取到的状态是旧的。
        update_fields = ["snapshot"]
        existing.snapshot = live
        # change_summary 只讲"规则改了什么"：仅身份字段变化时不重算，避免
        # "状态 draft→published" 之类噪声淹没真正的规则差异。
        if any(
            normalized_existing.get(field) != normalized_live.get(field)
            for field in version_history.RESTORABLE_RULE_FIELDS
        ):
            previous = (
                AssignmentVersion.objects.filter(assignment=assignment)
                .exclude(task_version=assignment.task_version)
                .order_by("-task_version")
                .first()
            )
            existing.change_summary = (
                version_history.diff_snapshots(previous.snapshot, live)
                if previous is not None else []
            )
            update_fields.append("change_summary")
        # 改了作业却没升版（例如只改 rubric_version）时，行与快照必须同步
        if existing.rubric_version != assignment.rubric_version:
            existing.rubric_version = assignment.rubric_version
            update_fields.append("rubric_version")
        existing.save(update_fields=update_fields)
        logger.info(
            "snapshot refreshed from legacy: assignment_id=%s task_version=%s fields=%s",
            assignment.assignment_id,
            assignment.task_version,
            ",".join(update_fields),
        )
        return existing

    previous = (
        AssignmentVersion.objects.filter(assignment=assignment)
        .exclude(task_version=assignment.task_version)
        .order_by("-task_version")
        .first()
    )
    version, _created = AssignmentVersion.objects.get_or_create(
        assignment=assignment,
        task_version=assignment.task_version,
        defaults={
            "rubric_version": assignment.rubric_version,
            "snapshot": live,
            "created_by": created_by,
            "change_reason": change_reason,
            "change_summary": (
                version_history.diff_snapshots(previous.snapshot, live)
                if previous is not None else []
            ),
        },
    )
    # ==== v0.7.2 版本恢复修正 end ====
    return version


def _apply_post_rule_fields(request, assignment: Assignment) -> list:
    """Parse the extra rule fields posted by the teacher form.

    Returns the names of fields that were provided. Raises ValueError with a
    human-readable message when JSON is malformed or of the wrong shape.
    """
    changed: list = []

    raw_videos = str(request.POST.get("required_videos_json") or "").strip()
    if raw_videos:
        try:
            parsed = json.loads(raw_videos)
        except json.JSONDecodeError as exc:
            raise ValueError(f"必看视频不是合法 JSON：{exc.msg}") from exc
        if not isinstance(parsed, list):
            raise ValueError("必看视频必须是 JSON 数组，例如 [\"视频一\"]。")
        assignment.required_videos = parsed
        changed.append("required_videos")

    raw_min = str(request.POST.get("min_learning_seconds") or "").strip()
    if raw_min:
        try:
            assignment.min_learning_seconds = int(raw_min)
        except ValueError as exc:
            raise ValueError("最低学习时长必须是整数秒。") from exc
        changed.append("min_learning_seconds")

    raw_fields = str(request.POST.get("fields_schema_json") or "").strip()
    if raw_fields:
        try:
            parsed = json.loads(raw_fields)
        except json.JSONDecodeError as exc:
            raise ValueError(f"作业字段定义不是合法 JSON：{exc.msg}") from exc
        if not isinstance(parsed, dict):
            raise ValueError("作业字段定义必须是 JSON 对象。")
        assignment.fields_schema = parsed
        changed.append("fields_schema")

    raw_rubric = str(request.POST.get("rubric_json") or "").strip()
    if raw_rubric:
        try:
            parsed = json.loads(raw_rubric)
        except json.JSONDecodeError as exc:
            raise ValueError(f"评分量表不是合法 JSON：{exc.msg}") from exc
        if not isinstance(parsed, dict):
            raise ValueError("评分量表必须是 JSON 对象。")
        assignment.rubric = parsed
        changed.append("rubric")

    return changed


MAX_ASSIGNMENT_MARKDOWN_BYTES = 2 * 1024 * 1024


def _apply_markdown_upload(request, assignment: Assignment) -> bool:
    """Validate and retain an uploaded assignment document in the account DB.

    The original text is snapshotted on publish, so students and teachers always
    see the exact document belonging to a task version. No file is written into
    the runtime data directories.
    """
    upload = request.FILES.get("source_markdown")
    if upload is None:
        return False
    filename = Path(str(upload.name or "")).name
    if Path(filename).suffix.lower() not in {".md", ".markdown"}:
        raise ValueError("作业文件必须是 .md 或 .markdown 格式。")
    if int(upload.size or 0) > MAX_ASSIGNMENT_MARKDOWN_BYTES:
        raise ValueError("作业 Markdown 不能超过 2 MB。")
    raw = upload.read(MAX_ASSIGNMENT_MARKDOWN_BYTES + 1)
    if len(raw) > MAX_ASSIGNMENT_MARKDOWN_BYTES:
        raise ValueError("作业 Markdown 不能超过 2 MB。")
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise ValueError("作业 Markdown 必须使用 UTF-8 编码。") from exc
    if not text.strip():
        raise ValueError("作业 Markdown 内容不能为空。")
    assignment.source_markdown = text
    assignment.source_filename = filename
    assignment.source_sha256 = hashlib.sha256(raw).hexdigest()
    return True


def timezone_now():
    # Kept as a small seam for deterministic isolated tests.
    from django.utils import timezone as django_timezone
    return django_timezone.now()


def _json_body(request) -> dict:
    try:
        payload = json.loads(request.body or b"{}")
    except (TypeError, ValueError, json.JSONDecodeError):
        return {}
    except RawPostDataException:
        # multipart 表单 POST：body 已被 POST/FILES 解析消费，按无 JSON 体处理，
        # 交给下面的 form 分支（曾因此 500）
        return {}
    return payload if isinstance(payload, dict) else {}


def _wizard_payload(request) -> dict:
    """向导输入：优先 JSON body，其次 form POST。"""
    body = _json_body(request)
    if body:
        return wizard.normalize(body)
    lists = {
        "group_ids": request.POST.getlist("group_ids"),
        "student_ids": request.POST.getlist("student_ids"),
        "exclude_ids": request.POST.getlist("exclude_ids"),
    }
    payload = wizard.normalize(request.POST, lists=lists)
    upload = request.FILES.get("source_markdown")
    if upload is not None:
        try:
            raw = upload.read(wizard.MAX_SOURCE_MARKDOWN + 1)
        except Exception:  # pragma: no cover - 读取异常按空处理
            raw = b""
        if len(raw) > wizard.MAX_SOURCE_MARKDOWN:
            raise ValueError("作业 Markdown 不能超过 2 MB。")
        try:
            payload["source_markdown"] = raw.decode("utf-8-sig")
        except UnicodeDecodeError as exc:
            raise ValueError("作业 Markdown 必须使用 UTF-8 编码。") from exc
        payload["source_filename"] = Path(str(upload.name or "")).name or "inline.md"
    return payload


def _report_scope(request):
    """报表筛选条件：学校 / 作业 / 分组 / 学习日，四个都可以为空。"""
    return {
        "school_name": str(request.GET.get("school") or "").strip(),
        "assignment_key": str(request.GET.get("assignment") or "").strip(),
        "group_id": str(request.GET.get("group") or "").strip(),
        "learning_day_key": str(request.GET.get("day") or "").strip(),
    }