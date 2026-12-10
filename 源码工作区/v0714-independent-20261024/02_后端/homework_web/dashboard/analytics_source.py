# -*- coding: utf-8 -*-
"""Read-only adapter from the live StudyCheck data model to analytics v2.4.1."""

from __future__ import annotations

import hmac
import hashlib
import json
import math
import os
import re
import sqlite3
from datetime import datetime, time, timedelta, timezone as dt_timezone
from functools import lru_cache
from pathlib import Path

from django.conf import settings
from django.http import JsonResponse
from django.shortcuts import get_object_or_404
from django.utils import timezone
from django.views.decorators.http import require_GET

from accounts.models import Profile
from . import audience
from .models import Assignment, StudentGroup, StudentLeave


def _authorized(request) -> bool:
    expected = os.getenv("ANALYTICS_SOURCE_TOKEN", "")
    supplied = request.headers.get("Authorization", "")
    return bool(expected) and len(expected) >= 16 and hmac.compare_digest(supplied, f"Bearer {expected}")


def _deny():
    return JsonResponse({"error": "forbidden"}, status=403)


def _course_id(assignment: Assignment) -> str:
    # The upstream contract asks for students by course but does not repeat the
    # selected assignment.  Give every published assignment its own course
    # scope so two assignments in one school can never leak target rosters into
    # each other.
    return f"assignment:{assignment.assignment_id}"


def _task_target(assignment: Assignment) -> int:
    videos = assignment.required_videos if isinstance(assignment.required_videos, list) else []
    if videos:
        return max(1, len(videos))
    source = assignment.source_markdown or ""
    episode_lines = re.findall(r"(?m)^\s*-\s*(?:P\d+|L\d+|Day\s*\d+|\d+\.)[^\n]*?(?:https?://|\uff5c\d{1,2}:\d{2})", source)
    return max(1, len(episode_lines))


def _window(assignment: Assignment):
    start = assignment.opens_at or assignment.created_at or timezone.now()
    due = assignment.deadline_at or (start + timedelta(days=28))
    if due <= start:
        due = start + timedelta(days=1)
    target = _task_target(assignment)
    weeks = max(1, math.ceil((due - start).total_seconds() / (7 * 86400)))
    return start, due, target, max(1, math.ceil(target / weeks))


def _groups():
    return list(StudentGroup.objects.filter(is_active=True).prefetch_related("members").order_by("school_name", "name"))


def _identity_id(school: str, name: str) -> str:
    return f"{school.strip()}\x1f{name.strip()}"


def _review_catalog() -> dict[str, dict]:
    path = Path(settings.REVIEW_DATABASE_PATH)
    if not path.is_file():
        return {}
    stat = path.stat()
    return _review_catalog_cached(str(path.resolve()), stat.st_mtime_ns, stat.st_size)


@lru_cache(maxsize=4)
def _review_catalog_cached(path_text: str, _mtime_ns: int, _size: int) -> dict[str, dict]:
    """Build stable read-only assignments for local/legacy submissions."""
    path = Path(path_text)
    uri = f"{path.resolve().as_uri()}?mode=ro"
    with sqlite3.connect(uri, uri=True, timeout=2.0) as connection:
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA query_only = ON")
        columns = {row[1] for row in connection.execute("PRAGMA table_info(review_results)")}
        required = {"school_name", "student_name", "assignment_name"}
        if not required.issubset(columns):
            return {}
        selected = [name for name in ("id", "school_name", "student_name", "assignment_name", "assignment_key",
                                      "learning_day_key", "checked_at", "created_at", "updated_at", "extra_json") if name in columns]
        rows = [dict(row) for row in connection.execute(f"SELECT {', '.join(selected)} FROM review_results")]
    grouped: dict[tuple[str, str], list[dict]] = {}
    for row in rows:
        school = str(row.get("school_name") or "").strip() or "未分类"
        title = str(row.get("assignment_name") or "").strip() or "未命名作业"
        grouped.setdefault((school, title), []).append(row)
    current = {(item.school_name.strip(), item.title.strip(), item.assignment_id) for item in Assignment.objects.all()}
    catalog = {}
    for (school, title), group_rows in grouped.items():
        raw_keys = {str(row.get("assignment_key") or "").strip() for row in group_rows}
        if any(school == current_school and (current_id in raw_keys or title == current_title)
               for current_school, current_title, current_id in current):
            continue
        public_id = "R-" + hashlib.sha1(f"{school}\x1f{title}".encode("utf-8")).hexdigest()[:16]
        per_student: dict[tuple[str, str], set[str]] = {}
        stamps = []
        for row in group_rows:
            identity = (str(row.get("school_name") or "").strip(), str(row.get("student_name") or "").strip())
            per_student.setdefault(identity, set()).update(_tasks(row))
            stamp = str(row.get("checked_at") or row.get("updated_at") or row.get("created_at") or "").strip()
            try:
                parsed = datetime.fromisoformat(stamp.replace("Z", "+00:00"))
                stamps.append(parsed if parsed.tzinfo else parsed.replace(tzinfo=dt_timezone.utc))
            except ValueError:
                pass
        target = max([len(tasks) for tasks in per_student.values()] or [1])
        first = min(stamps) if stamps else timezone.now()
        last = max(stamps) if stamps else first
        catalog[public_id] = {
            "assignment_id": public_id, "course_id": f"assignment:{public_id}", "school": school,
            "title": title, "raw_keys": sorted(raw_keys), "rows": group_rows, "identities": set(per_student),
            "start": first, "due": max(last + timedelta(days=7), first + timedelta(days=1)), "target": target,
        }
    return catalog


def _assignment_for(course_id: str, assignment_id: str) -> Assignment:
    item = Assignment.objects.filter(assignment_id=assignment_id).first()
    if item is None:
        raise Assignment.DoesNotExist
    if _course_id(item) != course_id:
        raise Assignment.DoesNotExist
    return item


def _target_identities(assignment: Assignment, class_id: str = "") -> set[tuple[str, str]]:
    identities = set(audience.identities_for_assignment(assignment))
    if class_id:
        group = StudentGroup.objects.filter(pk=class_id, is_active=True).prefetch_related("members").first()
        if group is None:
            return set()
        members = {(x.school_name.strip(), x.student_name.strip()) for x in group.members.all() if x.student_name.strip()}
        identities &= members
    return {(school.strip(), name.strip()) for school, name in identities if name.strip()}


def _readonly_rows(assignment: Assignment, identities: set[tuple[str, str]], before: str):
    path = Path(settings.REVIEW_DATABASE_PATH)
    if not path.is_file() or not identities:
        return []
    cutoff = datetime.fromisoformat(before.replace("Z", "+00:00"))
    uri = f"{path.resolve().as_uri()}?mode=ro"
    with sqlite3.connect(uri, uri=True, timeout=2.0) as connection:
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA query_only = ON")
        columns = {row[1] for row in connection.execute("PRAGMA table_info(review_results)")}
        wanted = [name for name in (
            "id", "submission_id", "upload_id", "school_name", "student_name", "assignment_name",
            "assignment_key", "learning_day_key", "checked_at", "created_at", "updated_at", "score",
            "max_score", "status", "extra_json",
        ) if name in columns]
        rows = connection.execute(f"SELECT {', '.join(wanted)} FROM review_results ORDER BY id").fetchall()
    result = []
    for raw in rows:
        row = dict(raw)
        identity = (str(row.get("school_name") or "").strip(), str(row.get("student_name") or "").strip())
        if identity not in identities:
            continue
        key = str(row.get("assignment_key") or "").strip()
        title = str(row.get("assignment_name") or "").strip()
        if key != assignment.assignment_id and title != assignment.title:
            continue
        stamp = str(row.get("checked_at") or row.get("updated_at") or row.get("created_at") or "").strip()
        try:
            parsed = datetime.fromisoformat(stamp.replace("Z", "+00:00"))
        except ValueError:
            continue
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=dt_timezone.utc)
        if parsed > cutoff:
            continue
        row["_submitted_at"] = parsed.astimezone(dt_timezone.utc)
        result.append(row)
    return result


def _catalog_rows(entry: dict, identities: set[tuple[str, str]], before: str):
    cutoff = datetime.fromisoformat(before.replace("Z", "+00:00"))
    result = []
    for raw in entry["rows"]:
        row = dict(raw)
        identity = (str(row.get("school_name") or "").strip(), str(row.get("student_name") or "").strip())
        if identity not in identities:
            continue
        stamp = str(row.get("checked_at") or row.get("updated_at") or row.get("created_at") or "").strip()
        try:
            parsed = datetime.fromisoformat(stamp.replace("Z", "+00:00"))
        except ValueError:
            continue
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=dt_timezone.utc)
        if parsed > cutoff:
            continue
        row["_submitted_at"] = parsed.astimezone(dt_timezone.utc)
        result.append(row)
    return result


def _tasks(row: dict) -> list[str]:
    try:
        extra = json.loads(str(row.get("extra_json") or "{}"))
    except (TypeError, ValueError):
        extra = {}
    tasks = set()
    if isinstance(extra, dict):
        answers = extra.get("answers")
        if isinstance(answers, dict):
            tasks.update(str(key).strip() for key in answers if str(key).strip())
        for item in extra.get("answer_window_evidence") or []:
            if isinstance(item, dict) and str(item.get("video_id") or "").strip():
                tasks.add(str(item["video_id"]).strip())
        marker = extra.get("progress_marker")
        if isinstance(marker, dict) and str(marker.get("video_id") or "").strip():
            tasks.add(str(marker["video_id"]).strip())
    if not tasks:
        tasks.add(str(row.get("learning_day_key") or f"legacy:{row.get('id')}").strip())
    return sorted(tasks)


@require_GET
def health(request):
    if not _authorized(request):
        return _deny()
    return JsonResponse({"status": "ok"})


@require_GET
def options(request):
    if not _authorized(request):
        return _deny()
    assignments = list(Assignment.objects.exclude(status=Assignment.Status.DRAFT).order_by("school_name", "-updated_at"))
    groups = _groups()
    courses = []
    for item in assignments:
        school = item.school_name.strip() or "未分类"
        course_id = _course_id(item)
        school_groups = [group for group in groups if group.school_name.strip() == school]
        courses.append({
            "course_id": course_id,
            "title": f"{school} · {item.title}",
            "assignments": [{"assignment_id": item.assignment_id, "title": item.title}],
            "classes": [{"class_id": str(group.pk), "title": group.name} for group in school_groups],
        })
    for entry in _review_catalog().values():
        school_groups = [group for group in groups if group.school_name.strip() == entry["school"]]
        courses.append({
            "course_id": entry["course_id"], "title": f"{entry['school']} · {entry['title']} · 历史导入",
            "assignments": [{"assignment_id": entry["assignment_id"], "title": entry["title"]}],
            "classes": [{"class_id": str(group.pk), "title": group.name} for group in school_groups],
        })
    return JsonResponse({"courses": courses})


@require_GET
def assignment_context(request, course_id: str, assignment_id: str):
    if not _authorized(request):
        return _deny()
    catalog = _review_catalog()
    if assignment_id in catalog and catalog[assignment_id]["course_id"] == course_id:
        entry = catalog[assignment_id]
        days = max(1, math.ceil((entry["due"] - entry["start"]).total_seconds() / (7 * 86400)))
        return JsonResponse({
            "assignment_id": assignment_id, "course_id": course_id, "title": entry["title"],
            "start_at": entry["start"].astimezone(dt_timezone.utc).isoformat().replace("+00:00", "Z"),
            "due_at": entry["due"].astimezone(dt_timezone.utc).isoformat().replace("+00:00", "Z"),
            "extension_due_at": None, "weekly_expected_count": max(1, math.ceil(entry["target"] / days)),
            "total_required_count": entry["target"],
        })
    try:
        item = _assignment_for(course_id, assignment_id)
    except Assignment.DoesNotExist:
        return JsonResponse({"error": "not_found"}, status=404)
    start, due, target, weekly = _window(item)
    return JsonResponse({
        "assignment_id": item.assignment_id, "course_id": course_id, "title": item.title,
        "start_at": start.astimezone(dt_timezone.utc).isoformat().replace("+00:00", "Z"),
        "due_at": due.astimezone(dt_timezone.utc).isoformat().replace("+00:00", "Z"),
        "extension_due_at": None, "weekly_expected_count": weekly, "total_required_count": target,
    })


@require_GET
def students(request, course_id: str):
    if not _authorized(request):
        return _deny()
    assignment_id = course_id.removeprefix("assignment:")
    catalog = _review_catalog()
    entry = catalog.get(assignment_id)
    item = Assignment.objects.filter(assignment_id=assignment_id).first()
    if entry is not None:
        class_id = str(request.GET.get("class_id") or "").strip()
        # [exclusions] 内部 analytics-source：catalog 分支先过滤。
        from dashboard.exclusions import exclude_identities as _exclude_identities

        identities = _exclude_identities(set(entry["identities"]))
        if class_id:
            group = StudentGroup.objects.filter(pk=class_id, is_active=True).prefetch_related("members").first()
            members = {(x.school_name.strip(), x.student_name.strip()) for x in group.members.all()} if group else set()
            identities &= members
        groups = _groups()
        primary_group = {}
        for group in groups:
            for member in group.members.all():
                primary_group.setdefault((member.school_name.strip(), member.student_name.strip()), str(group.pk))
        return JsonResponse([{
            "student_id": _identity_id(school, name), "display_name": name,
            "class_id": class_id or primary_group.get((school, name), "未分组"), "course_id": course_id,
            "personal_total_required_count": entry["target"], "baseline_completed_count": 0,
            "cumulative_completed_count": None, "cumulative_completed_at": None,
        } for school, name in sorted(identities)], safe=False)
    if item is None:
        return JsonResponse([], safe=False)
    class_id = str(request.GET.get("class_id") or "").strip()
    identities = _target_identities(item, class_id)
    groups = _groups()
    primary_group = {}
    for group in groups:
        for member in group.members.all():
            primary_group.setdefault((member.school_name.strip(), member.student_name.strip()), str(group.pk))
    target = _task_target(item)
    payload = [{
        "student_id": _identity_id(school, name), "display_name": name,
        "class_id": class_id or primary_group.get((school, name), "未分组"), "course_id": course_id,
        "personal_total_required_count": target, "baseline_completed_count": 0,
        "cumulative_completed_count": None, "cumulative_completed_at": None,
    } for school, name in sorted(identities)]
    return JsonResponse(payload, safe=False)


@require_GET
def submissions(request, assignment_id: str):
    if not _authorized(request):
        return _deny()
    catalog = _review_catalog()
    entry = catalog.get(assignment_id)
    item = Assignment.objects.filter(assignment_id=assignment_id).first()
    if item is None and entry is None:
        return JsonResponse({"error": "not_found"}, status=404)
    requested = set(request.GET.getlist("student_id"))
    identities = _target_identities(item) if item is not None else set(entry["identities"])
    if requested:
        identities = {identity for identity in identities if _identity_id(*identity) in requested}
    before = str(request.GET.get("before") or timezone.now().isoformat())
    payload = []
    rows = _readonly_rows(item, identities, before) if item is not None else _catalog_rows(entry, identities, before)
    for row in rows:
        score = float(row.get("score") or 0)
        maximum = float(row.get("max_score") or 0)
        quality = round(score * 100 / maximum, 2) if maximum > 0 else None
        review_status = str(row.get("status") or "").strip() or None
        base_id = str(row.get("submission_id") or row.get("upload_id") or row.get("id"))
        student_id = _identity_id(str(row.get("school_name") or ""), str(row.get("student_name") or ""))
        for index, task_id in enumerate(_tasks(row), 1):
            payload.append({
                "submission_id": f"{base_id}:{index}", "assignment_id": assignment_id,
                "student_id": student_id, "task_id": task_id,
                "submitted_at": row["_submitted_at"].isoformat().replace("+00:00", "Z"),
                "status": "completed", "quality_score": quality, "task_version": item.task_version if item is not None else 1,
                "review_status": review_status,
            })
    return JsonResponse(payload, safe=False)


@require_GET
def leave_periods(request):
    if not _authorized(request):
        return _deny()
    requested = set(request.GET.getlist("student_id"))
    start = datetime.fromisoformat(str(request.GET.get("overlap_start")).replace("Z", "+00:00")).date()
    end = datetime.fromisoformat(str(request.GET.get("overlap_end")).replace("Z", "+00:00")).date()
    payload = []
    for item in StudentLeave.objects.filter(leave_date__range=(start, end)):
        student_id = _identity_id(item.school_name, item.student_name)
        if requested and student_id not in requested:
            continue
        start_at = datetime.combine(item.leave_date, time.min, tzinfo=dt_timezone.utc)
        end_at = datetime.combine(item.leave_date, time.max, tzinfo=dt_timezone.utc)
        payload.append({"student_id": student_id, "start_at": start_at.isoformat().replace("+00:00", "Z"),
                        "end_at": end_at.isoformat().replace("+00:00", "Z"), "status": "approved",
                        "reason": item.reason or item.get_kind_display(), "duration_days": 1})
    return JsonResponse(payload, safe=False)
