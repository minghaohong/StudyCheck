"""页面渲染：教师端与学生端 HTML。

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
               plan_store, resubmit_store, rubric, schedule_ai, schedule_board, schedule_planner,
               schedule_store,
               student_view,
               versions as version_history, wizard)
from ..review_repository import (
    STATUS_LABELS,
    ReviewDataError,
    get_attachment,
    get_record,
    get_submission_record,
    list_review_history,
    list_submission_versions,
    list_latest_records,
    list_student_records,
    list_teacher_records,
    submission_ids_for_records,
)

logger = logging.getLogger(__name__)

from .common import (
    _apply_markdown_upload,
    _apply_post_rule_fields,
    _ensure_assignment_snapshot,
    _report_scope,
    _require_record_access,
    _teacher_operations_context,
    _wizard_payload,
    timezone_now,
)


@roles_required(Profile.Role.TEACHER, Profile.Role.ADMIN)
def teacher_assignments(request):
    action = str(request.POST.get("action") or "")
    if request.method == "POST" and action == "create_group":
        school = str(request.POST.get("group_school_name") or "").strip()
        name = str(request.POST.get("group_name") or "").strip()
        if school and name:
            _group, created = StudentGroup.objects.get_or_create(
                school_name=school, name=name,
                defaults={"description": str(request.POST.get("group_description") or "").strip(), "created_by": request.user},
            )
            messages.success(request, "分组已创建。" if created else "该分组已存在。")
        else:
            messages.error(request, "请填写学校和分组名称。")
        return redirect("teacher-assignments")
    if request.method == "POST" and action == "update_group_members":
        group = get_object_or_404(StudentGroup, pk=request.POST.get("group_id"))
        member_ids = request.POST.getlist("member_ids")
        members = Profile.objects.filter(pk__in=member_ids, role=Profile.Role.STUDENT, school_name=group.school_name)
        group.members.set(members)
        messages.success(request, f"“{group.name}”已更新为 {members.count()} 名学生。")
        return redirect("teacher-assignments")
    form = AssignmentForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        assignment = form.save(commit=False)
        assignment.created_by = request.user
        # ==== doubao assignment_delivery begin ====
        try:
            _apply_post_rule_fields(request, assignment)
            _apply_markdown_upload(request, assignment)
        except ValueError as exc:
            messages.error(request, str(exc))
            return render(request, "dashboard/teacher_assignments.html", {
                "form": form,
                "assignments": Assignment.objects.select_related("created_by").all(),
            })
        assignment.save()
        form.save_m2m()
        assignment.publish_scope = audience.scope_snapshot(audience.resolve_for_assignment(assignment))
        assignment.save(update_fields=["publish_scope"])
        if assignment.status == Assignment.Status.PUBLISHED:
            _ensure_assignment_snapshot(assignment, created_by=request.user)
        # ==== doubao assignment_delivery end ====
        messages.success(request, "作业已保存。")
        return redirect("teacher-assignments")
    assignments = Assignment.objects.select_related("created_by").prefetch_related("versions", "target_groups").all()
    groups = StudentGroup.objects.prefetch_related("members").all()
    # [exclusions] 作业列表页 metrics 的 students 查询改走统一口径。
    from dashboard.selectors import active_students as _active_students

    students = _active_students()
    return render(request, "dashboard/teacher_assignments.html", {
        "form": form,
        "assignments": assignments,
        "today_reminders": _assignment_reminders(assignments),
        "student_groups": groups,
        "student_profiles": students,
        "dashboard_metrics": {
            # [exclusions] students 现为 list（_active_students() 返回 list），
            # QuerySet 的 .count() 在此会抛 TypeError（2026-12-10 落盘轮实测：
            # 4 个教师页测试因此 500）。len() 与原计数含义一致。
            "students": len(students),
            "groups": groups.count(),
            "published": assignments.filter(status=Assignment.Status.PUBLISHED).count(),
            "memberships": sum(group.members.count() for group in groups),
        },
    })


@roles_required(Profile.Role.TEACHER, Profile.Role.ADMIN)
def teacher_students(request):
    # 学生管理 = 搜索 + 详情同一入口（2026-12-14 铭浩拍板）：
    # 四源并集（账号/谱系/云档案/评审），排除名单 32 人与测试身份
    # 显示打标、不进统计分母（分母口径不动）；普通教师搜索范围
    # 本轮沿用旧页不限校。详情走同一路由 ?school=&name=，不新增路由。
    from dashboard import student_search

    q = str(request.GET.get("q") or "").strip()[:120]
    school = str(request.GET.get("school") or "").strip()[:120]
    detail_name = str(request.GET.get("name") or "").strip()[:80]
    entries, source_errors = student_search.collect_identities()
    students = student_search.search_entries(entries, q)
    if school:
        students = [
            entry for entry in students
            if school.casefold() in entry["school"].casefold()
            or student_search._school_key(school) == student_search._school_key(entry["school"])
        ]
    detail = None
    detail_missing = False
    if detail_name:
        entry = student_search.find_entry(entries, school, detail_name)
        if entry is None:
            detail_missing = True
        else:
            detail = student_search.student_detail(entry)
            # 详情打开时名单收窄到同名结果，方便同名不同校对照。
            if not q:
                students = [e for e in students if e["name"] == detail_name]
    truncated = len(students) > 300
    return render(request, "dashboard/teacher_students.html", {
        "students": students[:300],
        "q": q,
        "school": school,
        "detail": detail,
        "detail_missing": detail_missing,
        "source_errors": source_errors,
        "truncated": truncated,
    })


@roles_required(Profile.Role.TEACHER, Profile.Role.ADMIN)
def teacher_settings(request):
    checks = [
        ("Django 数据库", Path(settings.DATABASES["default"]["NAME"]).parent.exists()),
        ("评审数据库", Path(settings.REVIEW_DATABASE_PATH).is_file()),
        ("提交附件目录", Path(settings.SUBMISSION_FILES_DIR).exists()),
        ("更新清单", Path(settings.UPDATES_MANIFEST_PATH).is_file()),
        ("E 测试状态目录", Path(settings.OPS_STATUS_DIR).exists()),
    ]
    return render(request, "dashboard/teacher_settings.html", {"checks": checks})


@roles_required(Profile.Role.STUDENT)
def student_dashboard(request):
    profile = request.user.profile
    school_name = profile.school_name.strip()
    student_name = profile.student_name.strip()
    context = {
        "review_page": None,
        "data_error": False,
        "profile_incomplete": not school_name or not student_name,
    }
    if not context["profile_incomplete"]:
        try:
            context["review_page"] = list_student_records(
                settings.REVIEW_DATABASE_PATH,
                school_name,
                student_name,
                page=request.GET.get("page", 1),
                per_page=20,
            )
        except ReviewDataError as error:
            logger.warning("Review data query failed: %s", error.code)
            context["data_error"] = True
    return render(request, "dashboard/student_dashboard.html", context)


def _teacher_today_focus(records, today=None):
    """S4/A8 老师首页“今日关注”：今日谁没学、哪些分数可疑、与昨天对比。

    只用教师端已加载的 latest_records（同一最新行规则），不另读库；
    “逾期”不在此列（认领/截止数据在今日看板，不在此重复算）。
    可疑 = 同一学生 10 分钟内满分 >= 4 个（与 I04 突发规则同值）。
    """
    from datetime import date as _date
    if today is None:
        today = django_timezone.localdate()
    yesterday = today - timedelta(days=1)
    today_s = today.isoformat()
    yday_s = yesterday.isoformat()
    today_rows = [r for r in records if (r.checked_at or "")[:10] == today_s]
    yday_rows = [r for r in records if (r.checked_at or "")[:10] == yday_s]
    studied_today = {(r.school_name, r.student_name) for r in today_rows}
    all_students = {(r.school_name, r.student_name) for r in records}
    not_studied = sorted(n for (s, n) in all_students - studied_today)
    full_today = {}
    for r in today_rows:
        if r.score is not None and r.max_score and r.score == r.max_score:
            full_today.setdefault(r.student_name, []).append(r)
    suspicious = []
    for name, rows_ in sorted(full_today.items()):
        times = sorted(_parse_focus_dt(r.checked_at) for r in rows_)
        times = [t for t in times if t is not None]
        best = 0
        win = None
        for i, t in enumerate(times):
            j = i
            while j < len(times) and (times[j] - t) <= timedelta(minutes=10):
                j += 1
            if j - i > best:
                best = j - i
                win = (times[i], times[j - 1])
        if best >= 4:
            suspicious.append({
                "student": name,
                "count_in_window": best,
                "window_start": win[0].strftime("%H:%M"),
                "window_end": win[1].strftime("%H:%M"),
                "total_full_day": len(rows_),
            })
    return {
        "today": today_s,
        "not_studied_count": len(not_studied),
        "not_studied": not_studied,
        "suspicious": suspicious,
        "today_counts": {
            "rows": len(today_rows),
            "students": len(studied_today),
            "full": sum(len(v) for v in full_today.values()),
        },
        "yesterday_counts": {
            "rows": len(yday_rows),
            "students": len({(r.school_name, r.student_name) for r in yday_rows}),
            "full": sum(1 for r in yday_rows if r.score is not None and r.max_score and r.score == r.max_score),
        },
    }


def _parse_focus_dt(value):
    try:
        return datetime.fromisoformat(str(value or "").replace("Z", "+00:00"))
    except ValueError:
        return None


@roles_required(Profile.Role.TEACHER, Profile.Role.ADMIN)
def teacher_dashboard(request):
    filters = {
        "school": request.GET.get("school", "").strip()[:120],
        "assignment": request.GET.get("assignment", "").strip()[:160],
        "student": request.GET.get("student", "").strip()[:80],
        "learning_day": request.GET.get("learning_day", "").strip()[:80],
        "status": request.GET.get("status", "").strip(),
    }
    if filters["status"] not in STATUS_LABELS:
        filters["status"] = ""

    context = {
        "review_page": None,
        "data_error": False,
        "filters": filters,
        "filter_query": urlencode(
            {name: value for name, value in filters.items() if value}
        ),
        "status_options": STATUS_LABELS.items(),
        "operations": None,
    }
    try:
        context["review_page"] = list_teacher_records(
            settings.REVIEW_DATABASE_PATH,
            filters=filters,
            page=request.GET.get("page", 1),
            per_page=50,
        )
        latest_records = list_latest_records(settings.REVIEW_DATABASE_PATH)
        context["operations"] = _teacher_operations_context(
            latest_records,
            selected_assignment=str(request.GET.get("overview_assignment") or "").strip(),
        )
        context["overview_metrics"] = _teacher_overview_metrics(latest_records)
        context["today_focus"] = _teacher_today_focus(latest_records)
    except ReviewDataError as error:
        logger.warning("Review data query failed: %s", error.code)
        context["data_error"] = True
    return render(request, "dashboard/teacher_dashboard.html", context)


def _teacher_overview_metrics(records):
    """Return stable, teacher-facing counts from the same latest-row rule as the list."""
    # [exclusions] 教师首页总览：最新记录先过滤，否则分母含被排除者。
    from dashboard.exclusions import exclude_records

    records = tuple(exclude_records(records))
    students = {(item.school_name, item.student_name) for item in records}
    assignments = {item.assignment_key or item.assignment_name for item in records}
    passed = sum(item.status in {"passed", "self_check_passed", "teacher_approved"} for item in records)
    attention = sum(item.status in {"warning", "failed", "error", "needs_manual_review", "self_check_failed", "self_check_warning", "self_check_error", "returned_for_revision"} for item in records)
    score_rates = [100 * item.score / item.max_score for item in records if item.max_score and item.score is not None]
    return {
        "submissions": len(records),
        "students": len(students),
        "assignments": len(assignments),
        "passed": passed,
        "attention": attention,
        "average_score": (sum(score_rates) / len(score_rates)) if score_rates else None,
    }


@roles_required(Profile.Role.TEACHER, Profile.Role.ADMIN)
def teacher_analytics(request):
    """数据看板：按学校 / 作业 / 分组分别查看不同口径的数据。"""
    from ..analytics import build_analytics

    context = build_analytics(
        school_name=str(request.GET.get("school") or "").strip(),
        assignment_key=str(request.GET.get("assignment") or "").strip(),
        group_id=str(request.GET.get("group") or "").strip(),
    )
    from ..group_learning_analytics import build_group_learning_analytics
    context["learning_groups"] = build_group_learning_analytics(
        request,
        selected_group_id=str(request.GET.get("group") or "").strip(),
    )
    return render(request, "dashboard/teacher_analytics.html", context)


@roles_required(Profile.Role.TEACHER, Profile.Role.ADMIN)
def teacher_reminders(request):
    assignment_key = str(request.GET.get("assignment") or "").strip()
    try:
        operations = _teacher_operations_context(
            list_latest_records(settings.REVIEW_DATABASE_PATH),
            selected_assignment=assignment_key,
        )
    except ReviewDataError:
        operations = {"assignment_options": [], "selected_key": "", "selected_name": "", "completed": [], "missing": [], "notice_stats": {"total": 0, "delivered": 0, "read": 0}}
    notices = StudentNotification.objects.select_related("created_by").order_by("-created_at")[:100]
    return render(request, "dashboard/teacher_reminders.html", {"operations": operations, "notices": notices})


@login_required
def submission_detail(request, submission_id):
    try:
        record = get_record(settings.REVIEW_DATABASE_PATH, submission_id)
    except ReviewDataError as error:
        logger.warning("Review data query failed: %s", error.code)
        return render(
            request,
            "dashboard/submission_detail.html",
            {"record": None, "data_error": True},
        )

    if record is None:
        raise Http404

    _require_record_access(request.user, record)

    versions = list_submission_versions(
        settings.REVIEW_DATABASE_PATH,
        school_name=record.school_name,
        assignment_key=record.assignment_key,
        student_id=record.student_id,
    ) if record.student_id else ()
    version_ids = [version.submission_id for version in versions]
    feedback_history = TeacherFeedback.objects.filter(review_record_id=record.id).select_related("reviewer")
    if version_ids:
        from django.db.models import Q
        feedback_history = TeacherFeedback.objects.filter(
            Q(review_record_id=record.id) | Q(submission_id__in=version_ids)
        ).select_related("reviewer").distinct()
    # 有量表就按维度打分（teacher_score 由各项自动汇总），没有就退回只打总分。
    rubric_items = rubric.items_for_assignment_key(record.assignment_key)
    # 历史结论里带上「准确性 32/40 · 完整性 18/20」，教师回看时知道分扣在哪。
    feedback_history = list(feedback_history)
    for item in feedback_history:
        item.rubric_summary_text = rubric.summarize(item.rubric_scores)
    feedback_form = (
        TeacherFeedbackForm(rubric_items=rubric_items)
        if role_for_user(request.user) in {Profile.Role.TEACHER, Profile.Role.ADMIN}
        else None
    )
    try:
        grade_history = list_review_history(settings.REVIEW_DATABASE_PATH, record.id)
    except Exception:
        grade_history = ()
    return render(
        request,
        "dashboard/submission_detail.html",
        {
            "record": record,
            "data_error": False,
            "versions": versions,
            "grade_history": grade_history,
            "feedback_history": feedback_history,
            "feedback_form": feedback_form,
            "rubric_items": rubric_items,
            "rubric_total": rubric.total_max(rubric_items),
        },
    )


def _assignment_reminders(assignments) -> list[dict]:
    """Build concise teacher-facing reminders instead of exposing raw JSON."""
    now = timezone_now()
    reminders = []
    for item in assignments:
        if item.status == Assignment.Status.DRAFT:
            reminders.append({"level": "draft", "title": item.title, "message": "仍是草稿，学生端暂不可见。"})
            continue
        if item.status != Assignment.Status.PUBLISHED:
            continue
        if item.opens_at and item.opens_at > now:
            delta = item.opens_at - now
            if delta.total_seconds() <= 86400:
                reminders.append({"level": "upcoming", "title": item.title, "message": f"将在今天 {item.opens_at:%H:%M} 开放。"})
            continue
        if item.deadline_at:
            delta = item.deadline_at - now
            if delta.total_seconds() < 0:
                reminders.append({"level": "overdue", "title": item.title, "message": "已超过截止时间，请关闭作业或延长截止时间。"})
            elif delta.total_seconds() <= 86400:
                reminders.append({"level": "due", "title": item.title, "message": f"将在今天 {item.deadline_at:%H:%M} 截止。"})
    return reminders


@roles_required(Profile.Role.TEACHER, Profile.Role.ADMIN)
def teacher_wizard(request):
    """发布作业向导（六步）。编辑时带 assignment_id。"""
    assignment = None
    raw_id = str(request.GET.get("assignment") or request.POST.get("assignment_id") or "").strip()
    if raw_id.isdigit():
        # 编辑链接带的是内部主键；公开编号 A-xxxx 也接受，方便从作业列表跳转
        assignment = Assignment.objects.filter(pk=int(raw_id)).first()
    if assignment is None and raw_id:
        assignment = Assignment.objects.filter(assignment_id=raw_id).first()

    if request.method == "POST":
        try:
            payload = _wizard_payload(request)
        except ValueError as exc:
            messages.error(request, str(exc))
            return redirect("teacher-wizard")
        checked = wizard.validate(payload)
        if not checked["ok"]:
            for item in checked["errors"][:6]:
                messages.error(request, item["text"])
            return redirect("teacher-wizard")
        saved = wizard.save_assignment(payload, user=request.user, assignment=assignment)
        if saved.status == Assignment.Status.PUBLISHED:
            _ensure_assignment_snapshot(saved, created_by=request.user)
        messages.success(request, f"作业《{saved.title}》已保存，覆盖 {saved.publish_scope.get('count', 0)} 名学生。")
        return redirect("teacher-assignments")

    data = wizard.bootstrap(school_name=str(request.GET.get("school") or ""))
    if assignment is not None:
        scope = audience.resolve_for_assignment(assignment)
        data["editing"] = {
            "id": assignment.pk,
            "assignment_id": assignment.assignment_id,
            "title": assignment.title,
            "school_name": assignment.school_name,
            "audience": assignment.audience,
            "priority": assignment.priority,
            "status": assignment.status,
            "instructions": assignment.instructions,
            "task_version": assignment.task_version,
            "rubric_version": assignment.rubric_version,
            "self_check_pass_score": assignment.self_check_pass_score,
            "min_learning_seconds": assignment.min_learning_seconds,
            "required_videos": assignment.required_videos,
            "fields_schema": assignment.fields_schema,
            "rubric": assignment.rubric,
            "source_markdown": assignment.source_markdown,
            "source_filename": assignment.source_filename,
            # datetime-local 要的是浏览器本地时间的墙上值；库里是 UTC，
            # 直接 strftime 会把 UTC 当成本地时间回填，教师每保存一次
            # 日程就被平移一个时区偏移
            "opens_at": django_timezone.localtime(assignment.opens_at).strftime("%Y-%m-%dT%H:%M") if assignment.opens_at else "",
            "deadline_at": django_timezone.localtime(assignment.deadline_at).strftime("%Y-%m-%dT%H:%M") if assignment.deadline_at else "",
            "group_ids": list(assignment.target_groups.values_list("pk", flat=True)),
            "student_ids": list(assignment.target_students.values_list("pk", flat=True)),
            "exclude_ids": list(assignment.excluded_students.values_list("pk", flat=True)),
        }
        data["coverage"] = {
            "mode": scope["mode"],
            "mode_label": scope["mode_label"],
            "count": scope["count"],
            "groups": scope["groups"],
            "excluded": scope["excluded"],
            "names": scope["names"],
            "names_truncated": scope["names_truncated"],
            "scope_note": scope["scope_note"],
        }
        data["preview"] = student_view.build_preview(payload=data["editing"], scope=scope)
    else:
        data["editing"] = None
        data["coverage"] = None
        data["preview"] = None
    return render(request, "dashboard/teacher_wizard.html", data)


@roles_required(Profile.Role.TEACHER, Profile.Role.ADMIN)
def teacher_notifications(request):
    """通知中心：发送记录 + 送达/已读三态。"""
    data = notification_center.center(
        assignment_key=str(request.GET.get("assignment") or "").strip(),
        audience_type=str(request.GET.get("audience") or "").strip(),
        state=str(request.GET.get("state") or "").strip(),
        keyword=str(request.GET.get("keyword") or "").strip(),
    )
    data["trend"] = notification_center.recent_days(7)
    # 候选收件人：按所选作业的目标学生
    assignment_key = data["filters"]["assignment_key"]
    recipients = []
    if assignment_key:
        resolved = notification_center.resolve_recipients(
            assignment_key=assignment_key, audience_type=notification_center.AUDIENCE_ALL
        )
        recipients = [
            {"key": audience.student_key(item), "school": (item.school_name or "").strip(), "name": (item.student_name or "").strip()}
            for item in (
                audience.resolve_for_assignment(
                    Assignment.objects.filter(assignment_id=assignment_key).first()
                )["students"] if Assignment.objects.filter(assignment_id=assignment_key).exists() else []
            )
        ]
        if resolved.get("ok"):
            data["resolved_note"] = resolved.get("scope_note", "")
    data["recipients"] = recipients
    group_queryset = StudentGroup.objects.filter(is_active=True)
    selected_assignment = Assignment.objects.filter(assignment_id=assignment_key).first() if assignment_key else None
    if selected_assignment is not None:
        group_queryset = group_queryset.filter(school_name=selected_assignment.school_name)
    data["groups"] = [
        {"id": item.pk, "name": item.name, "school": item.school_name,
         "member_count": item.members.filter(role=Profile.Role.STUDENT, user__is_active=True).count()}
        for item in group_queryset.order_by("school_name", "name")
    ]
    return render(request, "dashboard/teacher_notifications.html", data)


@roles_required(Profile.Role.TEACHER, Profile.Role.ADMIN)
def teacher_versions(request, assignment_id):
    """作业版本历史页。"""
    assignment = get_object_or_404(
        Assignment.objects.prefetch_related("versions"), pk=assignment_id
    )
    data = version_history.build_history(assignment)
    data["recent"] = version_history.recent_changes()
    return render(request, "dashboard/teacher_versions.html", data)


@roles_required(Profile.Role.TEACHER, Profile.Role.ADMIN)
def teacher_reports(request):
    """教学报表：完成率、常见错误、评分偏差、异常学生、按薄弱点补发。"""
    from .. import reports as teaching_reports

    context = teaching_reports.build_reports(**_report_scope(request))
    context["can_export"] = True
    return render(request, "dashboard/teacher_reports.html", context)


@roles_required(Profile.Role.TEACHER, Profile.Role.ADMIN)
def teacher_grading(request):
    """教师批量评分看板。"""
    data = grading.build_queue(
        assignment_key=str(request.GET.get("assignment") or "").strip(),
        school_name=str(request.GET.get("school") or "").strip(),
        student=str(request.GET.get("student") or "").strip(),
        state=str(request.GET.get("state") or "pending").strip(),
        group_id=str(request.GET.get("group") or "").strip(),
        page=request.GET.get("page", 1),
        page_size=request.GET.get("page_size", 50),
    )
    from ..models import StudentGroup

    data["options"] = {
        "assignments": [
            {"key": key, "title": title or key, "school": school}
            for key, title, school in data.get("assignment_options", [])
        ],
        "schools": data.get("school_options", []),
        "groups": [
            {"id": item.pk, "name": item.name, "school": item.school_name}
            for item in StudentGroup.objects.filter(is_active=True).order_by("school_name", "name")
        ],
    }
    return render(request, "dashboard/teacher_grading.html", data)


@roles_required(Profile.Role.TEACHER, Profile.Role.ADMIN)
def teacher_resubmit_requests(request):
    """Teacher review queue for expired answer-window applications."""
    state = str(request.GET.get("state") or "pending").strip()
    try:
        resubmit_store.init_tables(settings.REVIEW_DATABASE_PATH)
        items = resubmit_store.list_requests(settings.REVIEW_DATABASE_PATH, status=state)
    except (resubmit_store.ResubmitError, OSError, sqlite3.Error) as exc:
        items = []
        messages.error(request, f"补交申请暂不可用：{exc}")
    return render(request, "dashboard/teacher_resubmit_requests.html", {"items": items, "state": state})


def _schedule_roster() -> list[dict]:
    """名单 = 所有在册看板学生，按（学校，姓名）去重；同一人在多个看板只算一次。"""
    rows = BoardStudent.objects.filter(is_active=True).values("student_name", "school_name")
    roster: dict[tuple[str, str], dict] = {}
    for row in rows:
        name = str(row["student_name"] or "").strip()
        school = str(row["school_name"] or "").strip()
        if not name:
            continue
        key = schedule_board.roster_key(school, name)
        item = roster.setdefault(key, {"student_name": name, "school_name": school, "board_count": 0})
        item["board_count"] += 1
    return list(roster.values())


@require_GET
@roles_required(Profile.Role.TEACHER, Profile.Role.ADMIN)
def teacher_schedules(request):
    """课表汇总：上传率、未确认名单、空闲时间矩阵、导出。"""
    database = settings.REVIEW_DATABASE_PATH
    try:
        schedule_store.init_tables(database)
        schedules = schedule_store.list_schedules(database)
    except (OSError, sqlite3.Error) as exc:
        schedules = []
        messages.error(request, f"课表数据暂不可用：{exc}")

    if request.GET.get("format") == "csv":
        rows = schedule_board.export_rows(schedules)
        body = "\ufeff" + schedule_board.to_csv(rows)
        response = HttpResponse(body, content_type="text/csv; charset=utf-8")
        response["Content-Disposition"] = 'attachment; filename="schedules.csv"'
        return response

    try:
        week = max(1, min(60, int(request.GET.get("week") or 1)))
    except (TypeError, ValueError):
        week = 1
    roster = _schedule_roster()
    overview = schedule_board.build_overview(roster, schedules, week=week)

    # 报备是学生自己做的、不需要审批，老师不会收到任何通知；
    # 所以课表页必须主动显示「谁这几天不在」，否则请假在老师那边等于没发生。
    absences_by_student: dict[tuple[str, str], list[dict]] = {}
    try:
        plan_store.init_absence_tables(database)
        for record in plan_store.recent_absences(database):
            key = (str(record.get("school_name") or ""), str(record.get("student_name") or ""))
            absences_by_student.setdefault(key, []).append(record)
    except (OSError, sqlite3.Error):
        absences_by_student = {}
    for row in list(overview.get("confirmed") or []) + list(overview.get("unconfirmed") or []):
        row["absences"] = absences_by_student.get(
            (str(row.get("school_name") or ""), str(row.get("student_name") or "")), []
        )

    selected = str(request.GET.get("student") or "").strip()
    detail = None
    if selected:
        for item in schedules:
            if item["student_name"] == selected or f"{item['school_name']}·{item['student_name']}" == selected:
                payload = item.get("payload") or {}
                detail = {
                    "student_name": item["student_name"],
                    "school_name": item["school_name"],
                    "revision": item["revision"],
                    "confirmed_at": item["confirmed_at"],
                    "semester": payload.get("semester") or {},
                    "preferences": payload.get("preferences") or {},
                    "entry_count": len(payload.get("entries") or []),
                    "entries": [
                        {
                            **entry,
                            "weekday_label": schedule_board.WEEKDAY_LABELS.get(int(entry.get("weekday") or 0), "?"),
                        }
                        for entry in (payload.get("entries") or []) if isinstance(entry, dict)
                    ],
                    "unavailable": payload.get("unavailable") or [],
                }
                break
        if detail is None:
            messages.warning(request, "没有找到这位学生的已确认课表。")

    return render(request, "dashboard/teacher_schedules.html", {
        "overview": overview,
        "detail": detail,
        "week": week,
        "state": "schedules",
    })


def _parse_task_lines(text: str) -> list[dict]:
    """一行一个任务：「标题 | 分钟 | 截止日(可空) | 优先级(可空)」。

    用竖线而不是逗号，是因为标题里经常有逗号；教师也从 Excel 复制得来。
    """
    tasks: list[dict] = []
    for index, line in enumerate(str(text or "").splitlines(), start=1):
        raw = line.strip()
        if not raw or raw.startswith("#"):
            continue
        parts = [part.strip() for part in raw.replace("｜", "|").split("|")]
        title = parts[0]
        if not title:
            continue
        try:
            minutes = int(parts[1]) if len(parts) > 1 and parts[1] else 30
        except ValueError:
            minutes = 30
        deadline = parts[2] if len(parts) > 2 else ""
        try:
            priority = int(parts[3]) if len(parts) > 3 and parts[3] else 50
        except ValueError:
            priority = 50
        tasks.append({
            "task_id": f"t{index}",
            "title": title[:80],
            "minutes": max(5, min(600, minutes)),
            "deadline": deadline if len(deadline) == 10 else "",
            "priority": priority,
        })
    return tasks


@roles_required(Profile.Role.TEACHER, Profile.Role.ADMIN)
def teacher_plan_preview(request):
    """统一定量排期预览：任务量相同，排到各自的空闲时段。

    这一页只算、不发布：结果不写库、不下发学生，教师确认方案后才进下一步。
    """
    database = settings.REVIEW_DATABASE_PATH
    try:
        schedule_store.init_tables(database)
        schedules = schedule_store.list_schedules(database)
    except (OSError, sqlite3.Error) as exc:
        schedules = []
        messages.error(request, f"课表数据暂不可用：{exc}")

    form = {
        "tasks_text": "视频一 | 60 | \n视频二 | 90 | ",
        "start_date": "",
        "days": "7",
        "daily_max_minutes": "90",
        "max_chunk": "60",
        "split": "1",
        "week": "1",
        "scope_school": "",
        "engine": "rule",
    }
    # 可选的分配对象：已经确认过课表的学生（含学校），教师勾选后才参与分配。
    candidates = [
        {
            "student_name": str(item.get("student_name") or ""),
            "school_name": str(item.get("school_name") or ""),
            "revision": int(item.get("revision") or 0),
            "entry_count": len((item.get("payload") or {}).get("entries") or []),
            # 教师在勾人之前就要看到「这个学生晚上效率高 / 周三下午有社团」，
            # 否则只能先排一遍再从结果里猜为什么这么排。
            "preference": schedule_board.preference_summary(item.get("payload") or {}),
        }
        for item in schedules
    ]
    schools = sorted({item["school_name"] for item in candidates if item["school_name"]})
    selected_keys: list[str] = [
        f"{item['school_name']}||{item['student_name']}" for item in candidates
    ]
    plans: list[dict] = []
    skipped: list[dict] = []
    errors: list[str] = []
    engine_used = "rule"
    ai_model = ""
    engine_note = ""

    if request.method == "POST":
        form.update({key: str(request.POST.get(key) or "").strip() for key in form})
        raw_keys = request.POST.getlist("scope_student")
        if raw_keys:
            selected_keys = [str(key) for key in raw_keys]
        else:
            selected_keys = []
        scope_school = form["scope_school"]
        chosen = {
            (school, name) for school, name in
            (key.split("||", 1) if "||" in key else ("", key) for key in selected_keys)
        }
        scoped = [
            item for item in candidates
            if (item["school_name"], item["student_name"]) in chosen
            and (not scope_school or item["school_name"] == scope_school)
        ]
        tasks = _parse_task_lines(form["tasks_text"])
        if not tasks:
            errors.append("至少写一个任务，格式：标题 | 分钟 | 截止日。")
        try:
            days = max(1, min(14, int(form["days"] or 7)))
            daily_max = max(15, min(600, int(form["daily_max_minutes"] or 90)))
            max_chunk = max(15, min(240, int(form["max_chunk"] or 60)))
            week = max(1, min(60, int(form["week"] or 1)))
        except ValueError:
            errors.append("天数、每日上限、单段上限、周次必须是数字。")
            days, daily_max, max_chunk, week = 7, 90, 60, 1
        if not scoped:
            errors.append("请先勾选要分配的学生（可先按学校筛选再全选）。")
        if not errors:
            schedule_by_key = {
                (str(item.get("school_name") or ""), str(item.get("student_name") or "")): item
                for item in schedules
            }
            window = {
                "start_date": form["start_date"] or "2026-11-02",
                "days": days, "week": week,
                "daily_max_minutes": daily_max, "max_chunk": max_chunk,
            }
            eligible: list[dict] = []
            for candidate in scoped:
                item = schedule_by_key.get((candidate["school_name"], candidate["student_name"]))
                if not item:
                    continue
                payload = item.get("payload") or {}
                if not payload.get("entries"):
                    skipped.append({"student_name": candidate["student_name"],
                                    "reason": "课表里没有课程，无法排期"})
                    continue
                eligible.append({
                    "school_name": str(item.get("school_name") or ""),
                    "student_name": str(item.get("student_name") or ""),
                    "revision": int(item.get("revision") or 0),
                    "schedule": payload,
                })
            if window["start_date"] == "2026-11-02" and not form["start_date"]:
                # 没填开始日期就取第一个学生的学期起点，避免硬编码的日期混进方案。
                window["start_date"] = str(
                    (eligible[0]["schedule"].get("semester") or {}).get("start_date") or ""
                ) or window["start_date"]

            # 智能模式：模型只决定「谁在哪天做哪个任务」，具体时段仍由规则引擎落。
            if form.get("engine") == "ai":
                try:
                    ai_result = schedule_ai.propose(
                        students=eligible, tasks=tasks, window=window,
                    )
                except schedule_ai.AiUnavailable as exc:
                    engine_note = f"云端模型没有给出可用方案（{exc}），已改用规则引擎。"
                else:
                    plans = ai_result["plans"]
                    engine_used = "ai"
                    ai_model = ai_result.get("model") or ""

            if not plans:
                for student in eligible:
                    plan = schedule_planner.build_plan(
                        schedule=student["schedule"], tasks=tasks, week=week,
                        options={
                            "start_date": window["start_date"], "days": days,
                            "daily_max_minutes": daily_max, "max_chunk": max_chunk,
                            "split": form["split"] == "1",
                        },
                    )
                    plans.append({
                        "student_name": student["student_name"],
                        "school_name": student["school_name"],
                        "revision": student["revision"],
                        "plan": plan,
                    })
            if not schedules:
                errors.append("还没有学生上传确认课表，无法排期。")
            if plans and request.POST.get("action") == "save":
                # 保存的是「方案」，不是「发布」：学生此时还看不到。
                try:
                    plan_store.init_tables(database)
                    batch = plan_store.create_batch(
                        database,
                        title=form.get("plan_title") or f"第 {week} 周任务",
                        week=week,
                        start_date=form["start_date"] or "",
                        options={
                            "days": days, "daily_max_minutes": daily_max,
                            "max_chunk": max_chunk, "split": form["split"] == "1",
                            # 记录这次分配覆盖了谁：发布后通知与追责都以这份名单为准。
                            "scope": {
                                "type": "selected",
                                "students": [
                                    {"school_name": entry["school_name"],
                                     "student_name": entry["student_name"]}
                                    for entry in plans
                                ],
                                "requested": len(scoped),
                            },
                        },
                        created_by=request.user.get_username(),
                        plans=plans,
                    )
                except (plan_store.PlanError, OSError, sqlite3.Error) as exc:
                    errors.append(f"保存方案失败：{exc}")
                else:
                    messages.success(request, "方案已保存为草稿，确认无误后到「排期方案」里发布。")
                    return redirect("teacher-plans")

    return render(request, "dashboard/teacher_plan_preview.html", {
        "schedules": schedules,
        "candidates": candidates,
        "schools": schools,
        "selected_keys": selected_keys,
        "plans": plans,
        "skipped": skipped,
        "errors": errors,
        "form": form,
        "engine_used": engine_used,
        "ai_model": ai_model,
        "engine_note": engine_note,
        "ai_configured": schedule_ai.is_configured(),
        "state": "plan",
    })


@require_GET
@roles_required(Profile.Role.TEACHER, Profile.Role.ADMIN)
def teacher_plans(request):
    """排期方案列表：草稿可发布，发布后学生端可见。"""
    database = settings.REVIEW_DATABASE_PATH
    try:
        plan_store.init_tables(database)
        # 打开方案页时顺手把过了时间还没做的项标成「未完成」，教师看到的进度才是真的。
        plan_store.sweep_overdue(database)
        batches = plan_store.list_batches(database)
    except (OSError, sqlite3.Error) as exc:
        batches = []
        messages.error(request, f"方案数据暂不可用：{exc}")
    selected = str(request.GET.get("batch") or "").strip()
    detail = None
    if selected:
        try:
            detail = plan_store.get_batch(database, selected)
            if detail:
                grouped: dict[tuple[str, str], dict] = {}
                for item in plan_store.items_for_batch(database, selected):
                    key = (item["school_name"], item["student_name"])
                    bucket = grouped.setdefault(key, {
                        "student_name": item["student_name"],
                        "school_name": item["school_name"],
                        "items": [],
                    })
                    bucket["items"].append(item)
                detail["groups"] = list(grouped.values())
        except (OSError, sqlite3.Error) as exc:
            messages.error(request, f"读取方案失败：{exc}")
    return render(request, "dashboard/teacher_plans.html", {
        "batches": batches,
        "detail": detail,
        "state": "plans",
    })
