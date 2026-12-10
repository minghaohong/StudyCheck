"""Teacher read-only view of original and continuation personal episode MDs."""

from __future__ import annotations

import json
from collections import defaultdict
from datetime import date, timedelta

from django.conf import settings
from django.http import JsonResponse
from django.shortcuts import render
from django.views.decorators.http import require_GET, require_POST
from django.utils import timezone

from accounts.models import Profile, role_for_user
from .access import roles_required
from .course_lineage import summarize_student_lineage
from .homework_baseline import HomeworkBaselineError, build_homework_tracking, load_homework_baseline
from .personal_schedule import load_plans, pacing, set_plan
from .review_repository import ReviewDataError, _readonly_connection
from .roster_progress import _managed_identities


def _load_manifest():
    path = settings.PERSONAL_LINEAGE_MANIFEST_PATH
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if data.get("schema") != 1 or not isinstance(data.get("students"), list):
        return None
    return data


def _build(request, *, selected_group_override=None, selected_name_override=None):
    manifest = _load_manifest()
    if manifest is None:
        return {"ok": False, "error": "lineage_manifest_unavailable"}
    try:
        homework_baseline = load_homework_baseline(settings.PERSONAL_HOMEWORK_BASELINE_PATH)
    except HomeworkBaselineError as error:
        return {"ok": False, "error": str(error)}
    selected_group = str(
        selected_group_override
        if selected_group_override is not None
        else request.GET.get("group") or ""
    ).strip()
    if selected_group not in ("", "计算机学习小组", "电子学习小组", "产品经理学习小组"):
        return {"ok": False, "error": "invalid_group"}
    selected_name = str(
        selected_name_override
        if selected_name_override is not None
        else request.GET.get("name") or ""
    ).strip()
    allowed = None if role_for_user(request.user) == Profile.Role.ADMIN else _managed_identities(request.user)
    # [exclusions] 个人谱系页：manifest 学生先按身份过滤，再算 summary。
    from .exclusions import is_excluded as _is_excluded

    students = [student for student in manifest["students"]
                if not _is_excluded(student.get("school"), student.get("name"))
                and (not selected_group or student.get("group") == selected_group)
                and (not selected_name or student.get("name") == selected_name)
                and (allowed is None or (student.get("school"), student.get("name")) in allowed)]
    manifest_group = {
        (str(student.get("school") or "").strip(), str(student.get("name") or "").strip()): student.get("group")
        for student in manifest["students"]
    }
    homework_identities = {
        (str(row.get("school_name") or "").strip(), str(row.get("student_name") or "").strip())
        for row in homework_baseline["students"]
        if (not selected_name or str(row.get("student_name") or "").strip() == selected_name)
        and (not selected_group or manifest_group.get((str(row.get("school_name") or "").strip(), str(row.get("student_name") or "").strip())) == selected_group)
        and (allowed is None or (str(row.get("school_name") or "").strip(), str(row.get("student_name") or "").strip()) in allowed)
    }
    names = sorted({student["name"] for student in students} | {name for _school, name in homework_identities})
    if not names:
        empty_homework = build_homework_tracking(homework_baseline, [], identities=set())
        return {"ok": True, "students": [], "homework_students": [], "homework_summary": empty_homework["summary"],
                "homework_cutoff_at": empty_homework["cutoff_at"], "today": timezone.localdate().isoformat(),
                "summary": {"people": 0, "target": 0, "baseline": 0,
                            "report_calibration": 0, "pending_baseline": 0, "measured_watch": 0, "filled": 0, "remaining": 0}}
    placeholders = ",".join("?" for _ in names)
    try:
        with _readonly_connection(settings.REVIEW_DATABASE_PATH) as connection:
            profile_rows = connection.execute(
                f"SELECT student_name, school_name, snapshot_json FROM student_cloud_profiles WHERE student_name IN ({placeholders})",
                names,
            ).fetchall()
            review_rows = connection.execute(
                f"SELECT id, student_name, school_name, assignment_name, learning_day_key, upload_id, "
                f"checked_at, created_at, extra_json FROM review_results "
                f"WHERE student_name IN ({placeholders})",
                names,
            ).fetchall()
    except ReviewDataError:
        return {"ok": False, "error": "review_database_unavailable"}
    profiles = defaultdict(list)
    reviews = defaultdict(list)
    for row in profile_rows:
        profiles[(row["school_name"], row["student_name"])].append(row["snapshot_json"])
    for row in review_rows:
        reviews[(row["school_name"], row["student_name"])].append(dict(row))
    output = []
    homework_tracking = build_homework_tracking(
        homework_baseline,
        [dict(row) for row in review_rows],
        identities=homework_identities,
    )
    plans = load_plans(settings.PERSONAL_LINEAGE_SCHEDULE_PATH)
    today = timezone.localdate()
    for student in students:
        key = (student["school"], student["name"])
        courses = {}
        for snapshot_text in profiles.get(key, []):
            try:
                snapshot = json.loads(snapshot_text or "{}")
            except (ValueError, TypeError):
                continue
            courses.update(((snapshot.get("progress") or {}).get("courses") or {}))
        result = summarize_student_lineage(student, {"progress": {"courses": courses}}, reviews.get(key, []))
        result.update({"name": student["name"], "school": student["school"], "group": student["group"],
                       "candidate_status": student["candidate_status"], "issues": student["issues"]})
        result["pacing"] = pacing(plans.get(student["student_id"]), result["target_video_count"],
                                  result["recognized_unique_count"], today)
        result.pop("unmatched_video_keys", None)
        output.append(result)
    return {"ok": True, "students": output,
            "homework_students": homework_tracking["students"],
            "homework_summary": homework_tracking["summary"],
            "homework_cutoff_at": homework_tracking["cutoff_at"],
            "homework_source_file": homework_tracking["source_file"],
            "today": today.isoformat(),
            "summary": {"people": len(output), "target": sum(row["target_video_count"] for row in output),
                        "baseline": sum(row["student_report_or_cloud_baseline_count"] for row in output),
                        "report_calibration": sum(row["report_calibration_count"] for row in output),
                        "calibrated_baseline": sum(row["calibrated_baseline_count"] for row in output),
                        "pending_baseline": sum(row["pending_review_baseline_count"] for row in output),
                        "measured_watch": sum(row["measured_watch_count"] for row in output),
                        "filled": sum(row["filled_count"] for row in output),
                        "remaining": sum(row["remaining_video_count"] for row in output)}}


@require_GET
@roles_required(Profile.Role.TEACHER, Profile.Role.ADMIN)
def api(request):
    result = _build(request)
    return JsonResponse(result, status=200 if result["ok"] else 503 if result["error"] != "invalid_group" else 400)


@require_GET
@roles_required(Profile.Role.TEACHER, Profile.Role.ADMIN)
def page(request):
    result = _build(request)
    return render(request, "dashboard/personal_lineage.html", result)


@require_POST
@roles_required(Profile.Role.TEACHER, Profile.Role.ADMIN)
def set_schedule(request):
    selected_id = str(request.POST.get("student_id") or "").strip()
    selected_group = str(request.POST.get("group") or "").strip()
    try:
        start = date.fromisoformat(str(request.POST.get("start_date") or ""))
        due_text = str(request.POST.get("due_date") or "").strip()
        due = date.fromisoformat(due_text) if due_text else start + timedelta(days=13)
    except ValueError:
        return JsonResponse({"ok": False, "error": "invalid_date"}, status=400)
    if due < start or due > start + timedelta(days=13):
        return JsonResponse({"ok": False, "error": "deadline_must_be_within_14_days"}, status=400)
    result = _build(request)
    if not result["ok"]:
        return JsonResponse(result, status=503)
    selected = [row for row in result["students"] if
                (selected_id and row["student_id"] == selected_id) or
                (not selected_id and selected_group and row["group"] == selected_group)]
    if not selected:
        return JsonResponse({"ok": False, "error": "no_authorized_student"}, status=404)
    existing = load_plans(settings.PERSONAL_LINEAGE_SCHEDULE_PATH)
    if any(existing.get(row["student_id"], {}).get("start_date", start.isoformat()) != start.isoformat() for row in selected):
        return JsonResponse({"ok": False, "error": "already_active_start_date_is_fixed"}, status=409)
    for row in selected:
        set_plan(settings.PERSONAL_LINEAGE_SCHEDULE_PATH, row["student_id"], start, due,
                 row["recognized_unique_count"], request.user.username)
    return JsonResponse({"ok": True, "updated": len(selected), "start_date": start.isoformat(), "due_date": due.isoformat()})
