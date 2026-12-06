# -*- coding: utf-8 -*-
"""学生课表分析 + 智能排档接口（0.15.0）：只新增。

- GET /api/student/timetable/：读已确认课表 + 课表分析（读口径与
  GET /api/student/calendar/ 一致：student_id + school_name 查询参数）。
- POST /api/student/timetable/import/：导入已确认课表（契约 schema 1.0，
  写口径与认领接口一致：DeviceToken，Authorization: Bearer）。
- GET /api/student/smart-plan/：智能排档——课表分析 + O4 截止任务 → 每日计划，
  一次给全（analysis + tasks + plan），UI 下一轮直接渲染。

没有课表时三个读侧都返回 has_timetable=False + “未导入课表”，绝不编造空闲时段。
智能排档是只读计算，不写库；排期引擎复用 schedule_planner.build_plan，
任务与截止复用 calendar_api._student_entries（与 O4 日历同一口径）。
"""

from __future__ import annotations

import math
import sqlite3
from pathlib import Path
from typing import Any

from django.conf import settings
from django.utils import timezone
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_GET, require_POST

from accounts.models import Profile
from ..models import Assignment, ClaimRecord
from ..schedule_planner import build_plan
from ..schedule_store import ScheduleError, get_schedule, init_tables, save_schedule
from ..timetable_analysis import analyze_timetable, semester_week_index
from .api import _api_error, _api_json
from .calendar_api import _student_entries
from .common import _json_body, timezone_now
from .library_api import _read_scope, _token_identity

NO_TIMETABLE_MESSAGE = "未导入课表"
# 单视频作答窗口缺省 20 分钟（DeepSeek 提示词 §F）：没有更准的时长信息时，
# 一集按 20 分钟估算，依据写进 estimate_basis，UI 必须原样展示“估算”二字。
PER_EPISODE_MINUTES = 20
DEFAULT_TASK_MINUTES = 60
DEFAULT_PRIORITY = 50
MAX_PLAN_DAYS = 14


def _review_db_path() -> Path:
    return Path(settings.REVIEW_DATABASE_PATH)


def _load_schedule(student_id: str, school_name: str):
    """读已确认课表；返回 (record, payload) 或 None。

    读侧不建库：文件不存在或表不存在时按“未导入课表”处理，不自动建文件
    （sqlite3.connect 会建空文件，必须先 is_file() 守门）。
    """
    path = _review_db_path()
    if not path.is_file():
        return None
    try:
        record = get_schedule(path, student_name=student_id, school_name=school_name)
    except sqlite3.Error:
        return None
    if not record:
        return None
    payload = record.get("payload")
    if not isinstance(payload, dict):
        return None
    return record, payload


def _requested_week(request, payload: dict[str, Any]) -> int:
    semester = payload.get("semester") if isinstance(payload.get("semester"), dict) else {}
    try:
        semester_weeks = int(semester.get("weeks") or 18)
    except (TypeError, ValueError):
        semester_weeks = 18
    semester_weeks = max(1, min(60, semester_weeks))
    raw = request.GET.get("week")
    if raw is None:
        return semester_week_index(payload)
    try:
        week = int(raw)
    except (TypeError, ValueError):
        return semester_week_index(payload)
    return max(1, min(semester_weeks, week))


def _requested_days(request) -> int:
    try:
        days = int(request.GET.get("days") or 7)
    except (TypeError, ValueError):
        return 7
    return max(1, min(MAX_PLAN_DAYS, days))


def _trim_number(value: float) -> str:
    text = ("%.2f" % value).rstrip("0").rstrip(".")
    return text or "0"


def _claim_minutes(item) -> tuple[int, str]:
    hours = float(item.estimated_hours or 0)
    if hours > 0:
        minutes = max(1, int(round(hours * 60)))
        return minutes, "条目预计时长 %s 小时" % _trim_number(hours)
    count = int(item.episode_count or 0)
    if count > 0:
        return (count * PER_EPISODE_MINUTES,
                "共 %d 集 × 每集约 %d 分钟" % (count, PER_EPISODE_MINUTES))
    return DEFAULT_TASK_MINUTES, "无时长信息，按 %d 分钟估算" % DEFAULT_TASK_MINUTES


def _assignment_minutes(assignment) -> tuple[int, str]:
    seconds = int(assignment.min_learning_seconds or 0)
    if seconds > 0:
        minutes = max(1, math.ceil(seconds / 60))
        return minutes, "作业最低学习时长 %d 分钟" % minutes
    videos = assignment.required_videos or []
    if videos:
        return (len(videos) * PER_EPISODE_MINUTES,
                "共 %d 个必看视频 × 每集约 %d 分钟" % (len(videos), PER_EPISODE_MINUTES))
    return DEFAULT_TASK_MINUTES, "无时长信息，按 %d 分钟估算" % DEFAULT_TASK_MINUTES


def _tasks_from_entries(entries: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """O4 日历条目 → 排期任务（带时长估算与依据；估算不是实测）。"""
    claim_ids = [entry["claim_id"] for entry in entries
                 if entry.get("source") == "claim" and entry.get("claim_id")]
    claims = {}
    if claim_ids:
        claims = {claim.claim_id: claim for claim in ClaimRecord.objects.filter(
            claim_id__in=claim_ids).select_related("library_item")}
    assignment_ids = [entry["assignment_id"] for entry in entries if entry.get("assignment_id")]
    assignments = {}
    if assignment_ids:
        assignments = {item.assignment_id: item for item in Assignment.objects.filter(
            assignment_id__in=assignment_ids)}
    tasks: list[dict[str, Any]] = []
    for entry in entries:
        if entry.get("source") == "claim":
            claim = claims.get(entry.get("claim_id") or "")
            if claim is not None:
                minutes, basis = _claim_minutes(claim.library_item)
            else:
                minutes, basis = DEFAULT_TASK_MINUTES, "认领记录不存在，按 %d 分钟估算" % DEFAULT_TASK_MINUTES
            task_id = "claim:%s" % (entry.get("claim_id") or entry.get("title"))
            priority = DEFAULT_PRIORITY
        else:
            assignment = assignments.get(entry.get("assignment_id") or "")
            if assignment is not None:
                minutes, basis = _assignment_minutes(assignment)
                priority = int(assignment.priority or DEFAULT_PRIORITY)
            else:
                minutes, basis = DEFAULT_TASK_MINUTES, "作业记录不存在，按 %d 分钟估算" % DEFAULT_TASK_MINUTES
                priority = int(entry.get("priority") or DEFAULT_PRIORITY)
            task_id = "assignment:%s" % (entry.get("assignment_id") or entry.get("title"))
        tasks.append({
            "task_id": task_id,
            "title": entry["title"],
            "minutes": minutes,
            "deadline": entry["deadline_date"],
            "priority": priority,
            "source": entry.get("source"),
            "claim_id": entry.get("claim_id"),
            "assignment_id": entry.get("assignment_id"),
            "course_key": entry.get("course_key") or "",
            "status": entry["status"],
            "status_label": entry["status_label"],
            "is_overdue": entry["is_overdue"],
            "is_soon": entry["is_soon"],
            "days_until": entry["days_until"],
            "estimate_basis": basis,
        })
    return tasks


@require_GET
def student_timetable(request):
    """GET /api/student/timetable/：已确认课表 + 课表分析。"""
    scope, error = _read_scope(request)
    if error is not None:
        return error
    student_id, school_name, _class_name = scope
    today = timezone.localtime(timezone_now()).date()
    base = {"student_id": student_id, "today": today.isoformat()}
    loaded = _load_schedule(student_id, school_name) if school_name else None
    if loaded is None:
        return _api_json({
            **base, "has_timetable": False, "message": NO_TIMETABLE_MESSAGE,
            "week": None, "revision": None, "confirmed_at": None, "analysis": None,
        })
    record, payload = loaded
    week = _requested_week(request, payload)
    return _api_json({
        **base, "has_timetable": True, "week": week,
        "revision": record.get("revision"), "confirmed_at": record.get("confirmed_at"),
        "analysis": analyze_timetable(payload, week=week, today=today),
    })


@csrf_exempt
@require_POST
def student_timetable_import(request):
    """POST /api/student/timetable/import/：导入已确认课表（契约 JSON）。"""
    _user, _profile, student_id, school_name, error = _token_identity(request)
    if error is not None:
        return error
    body = _json_body(request)
    payload = body.get("payload")
    base_revision = body.get("base_revision", 0)
    path = _review_db_path()
    init_tables(path)
    try:
        saved = save_schedule(
            path, student_name=student_id, school_name=school_name,
            payload=payload, base_revision=base_revision, source="student-import",
        )
    except ScheduleError as exc:
        status = 409 if exc.code == "REVISION_CONFLICT" else 400
        return _api_error(exc.code, str(exc), status)
    return _api_json({
        "ok": True, "student_id": student_id, "school_name": school_name,
        "revision": saved.get("revision"), "unchanged": bool(saved.get("unchanged")),
        "payload_sha256": saved.get("payload_sha256"),
    })


@require_GET
def student_smart_plan(request):
    """GET /api/student/smart-plan/：智能排档（分析 + 任务 + 每日计划，一次给全）。"""
    scope, error = _read_scope(request)
    if error is not None:
        return error
    student_id, school_name, class_name = scope
    today = timezone.localtime(timezone_now()).date()
    base = {"student_id": student_id, "today": today.isoformat()}
    loaded = _load_schedule(student_id, school_name) if school_name else None
    if loaded is None:
        return _api_json({
            **base, "has_timetable": False, "message": NO_TIMETABLE_MESSAGE,
            "week": None, "analysis": None, "tasks": [],
            "plan": {"items": [], "unscheduled": [],
                     "totals": {"planned_minutes": 0, "planned_items": 0,
                                "unscheduled_minutes": 0}, "week": None},
        })
    record, payload = loaded
    week = _requested_week(request, payload)
    days = _requested_days(request)
    profile = Profile.objects.filter(
        role=Profile.Role.STUDENT,
        school_name=school_name,
        student_name=student_id,
        user__is_active=True,
    ).first()
    entries = _student_entries(student_id, school_name, class_name, profile, today)
    tasks = _tasks_from_entries(entries)
    plan = build_plan(schedule=payload, tasks=tasks, week=week,
                      options={"start_date": today.isoformat(), "days": days})
    return _api_json({
        **base, "has_timetable": True, "week": week,
        "revision": record.get("revision"),
        "analysis": analyze_timetable(payload, week=week, today=today),
        "tasks": tasks, "plan": plan,
    })
