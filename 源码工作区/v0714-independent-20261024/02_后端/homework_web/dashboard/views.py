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
from .forms import AssignmentForm, TeacherFeedbackForm
from .models import (Assignment, AssignmentVersion, BoardStudent, StudentGroup, StudentNotification,
                     TeacherFeedback)
from .access import roles_required
from .migration_health import dependency_status, migration_status
from . import (audience, grading, logical_assignment, notifications as notification_center,
               plan_store, resubmit_store, schedule_ai, schedule_board, schedule_planner,
               schedule_store,
               student_view,
               versions as version_history, wizard)
from .review_repository import (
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
SAFE_IMAGE_CONTENT_TYPES = {"image/jpeg", "image/png", "image/webp"}


def health(request):
    # ==== v0.7.2 部署预检 begin ====
    # 本项目没有在启动或部署脚本里自动迁移，而新表缺失时相关功能是
    # 「静默降级」的（补做次数记不进去、已掌握标记只存本机）。
    # 这里把迁移状态暴露出来，让监控能发现「服务活着但功能已退化」。
    #
    # ok 仍然表示「HTTP 服务正常」，结构性问题的信号交给 degraded：
    # 若把 ok 也改成 False，现有监控会把「漏跑迁移」误判成「服务挂了」。
    status = migration_status()
    deps = dependency_status()
    return JsonResponse({
        "ok": True,
        "service": "homework_web",
        "migrations": status,
        "dependencies": deps,
        "degraded": status["state"] != "ok" or deps["state"] != "ok",
    })
    # ==== v0.7.2 部署预检 end ====


COLLAB_MODULES = {
    "A": "课程需求与规则",
    "B": "学生端体验",
    "C": "提交与教师端",
    "D": "AI自查与质量规则",
    "E": "测试、集成与发布",
}


def _validate_collaboration_zip(upload) -> str | None:
    if not upload.name.lower().endswith(".zip"):
        return "只允许上传 ZIP 源码包。"
    if upload.size <= 0 or upload.size > settings.COLLAB_UPLOAD_MAX_BYTES:
        return "文件为空或超过 20MB 限制。"
    try:
        with zipfile.ZipFile(upload) as bundle:
            members = bundle.infolist()
            if not members or len(members) > 1000:
                return "压缩包为空或文件数量超过 1000。"
            if sum(item.file_size for item in members) > 100 * 1024 * 1024:
                return "解压后文件总量超过 100MB。"
            for item in members:
                path = PurePosixPath(item.filename)
                if path.is_absolute() or ".." in path.parts:
                    return "压缩包包含不安全路径。"
                mode = item.external_attr >> 16
                if stat.S_ISLNK(mode):
                    return "压缩包不能包含符号链接。"
                if path.name.lower() in {".env", "config.json", "id_rsa", "id_ed25519"}:
                    return f"压缩包包含禁止文件：{path.name}"
    except (zipfile.BadZipFile, OSError):
        return "文件不是有效的 ZIP 压缩包。"
    finally:
        upload.seek(0)
    return None


def collaboration_login(request):
    if request.user.is_authenticated:
        current_name = request.user.get_full_name().strip() or request.user.get_username().strip()
        if request.user.is_staff and current_name in settings.COLLAB_ALLOWED_UPLOADERS:
            return redirect("collaboration-upload")
    error = ""
    if request.method == "POST":
        selected_name = str(request.POST.get("name") or "").strip()
        if selected_name not in settings.COLLAB_ALLOWED_UPLOADERS:
            error = "请选择允许参与协作的姓名。"
        else:
            user = get_user_model().objects.filter(username=selected_name, is_staff=True, is_active=True).first()
            if user is None:
                error = "协作账号尚未建立，请联系管理员。"
            else:
                login(request, user, backend="django.contrib.auth.backends.ModelBackend")
                return redirect("collaboration-upload")
    return render(request, "dashboard/collaboration_login.html", {
        "allowed_names": sorted(settings.COLLAB_ALLOWED_UPLOADERS),
        "error": error,
    })


def collaboration_upload(request):
    if not request.user.is_authenticated:
        return redirect("collaboration-login")
    uploader_name = request.user.get_full_name().strip() or request.user.get_username().strip()
    if not request.user.is_staff or uploader_name not in settings.COLLAB_ALLOWED_UPLOADERS:
        raise PermissionDenied("此账号不在协作上传白名单中。")
    context = {"modules": COLLAB_MODULES, "errors": [], "uploader_name": uploader_name}
    if request.method != "POST":
        return render(request, "dashboard/collaboration_upload.html", context)

    module_id = str(request.POST.get("module_id") or "").strip().upper()
    upload = request.FILES.get("source_package")
    if module_id not in COLLAB_MODULES:
        context["errors"].append("请选择有效的负责板块。")
    if upload is None:
        context["errors"].append("请选择要上传的 ZIP 源码包。")
    elif error := _validate_collaboration_zip(upload):
        context["errors"].append(error)
    if context["errors"]:
        context.update(selected_module=module_id)
        return render(request, "dashboard/collaboration_upload.html", context, status=400)

    received_at = datetime.now(timezone.utc)
    submission_id = f"SC-{received_at:%Y%m%dT%H%M%SZ}-{uuid.uuid4().hex[:8]}"
    destination = Path(settings.COLLAB_UPLOAD_DIR) / submission_id
    destination.mkdir(parents=True, mode=0o750)
    package_path = destination / "source.zip"
    digest = hashlib.sha256()
    with package_path.open("xb") as target:
        for chunk in upload.chunks():
            digest.update(chunk)
            target.write(chunk)
    metadata = {
        "submission_id": submission_id,
        "uploader_name": uploader_name,
        "account": request.user.get_username(),
        "module_id": module_id,
        "module_name": COLLAB_MODULES[module_id],
        "original_filename": Path(upload.name).name,
        "size_bytes": upload.size,
        "sha256": digest.hexdigest(),
        "received_at": received_at.isoformat(),
        "status": "RECEIVED",
    }
    temporary = destination / "metadata.json.tmp"
    temporary.write_text(json.dumps(metadata, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    os.replace(temporary, destination / "metadata.json")
    return redirect(f"{request.path}?submitted={submission_id}")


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
    students = Profile.objects.filter(role=Profile.Role.STUDENT, user__is_active=True).order_by("school_name", "student_name")
    return render(request, "dashboard/teacher_assignments.html", {
        "form": form,
        "assignments": assignments,
        "today_reminders": _assignment_reminders(assignments),
        "student_groups": groups,
        "student_profiles": students,
        "dashboard_metrics": {
            "students": students.count(),
            "groups": groups.count(),
            "published": assignments.filter(status=Assignment.Status.PUBLISHED).count(),
            "memberships": sum(group.members.count() for group in groups),
        },
    })


@roles_required(Profile.Role.TEACHER, Profile.Role.ADMIN)
def teacher_assignment_update(request, assignment_id):
    assignment = get_object_or_404(Assignment, pk=assignment_id)
    if request.method != "POST":
        return redirect("teacher-assignments")
    form = AssignmentForm(request.POST, instance=assignment)
    if form.is_valid():
        updated = form.save(commit=False)
        # ==== doubao assignment_delivery begin ====
        try:
            rule_changed = _apply_post_rule_fields(request, updated)
            markdown_changed = _apply_markdown_upload(request, updated)
        except ValueError as exc:
            messages.error(request, str(exc))
            return redirect("teacher-assignments")
        if "task_version" in form.changed_data:
            updated.task_version = max(assignment.task_version + 1, updated.task_version)
        elif updated.status == Assignment.Status.PUBLISHED and (form.changed_data or rule_changed or markdown_changed):
            # Editing an already-published assignment bumps the task version so old
            # submissions keep pointing at the frozen snapshot they were made under.
            updated.task_version = assignment.task_version + 1
        updated.save()
        form.save_m2m()
        updated.publish_scope = audience.scope_snapshot(audience.resolve_for_assignment(updated))
        updated.save(update_fields=["publish_scope"])
        if updated.status == Assignment.Status.PUBLISHED:
            _ensure_assignment_snapshot(updated, created_by=request.user)
        # ==== doubao assignment_delivery end ====
        messages.success(request, "作业版本已更新。")
    else:
        messages.error(request, "作业更新失败，请检查填写内容。")
    return redirect("teacher-assignments")


@roles_required(Profile.Role.TEACHER, Profile.Role.ADMIN)
def teacher_students(request):
    students = Profile.objects.filter(role=Profile.Role.STUDENT).select_related("user").order_by("school_name", "student_name", "user__username")
    school = str(request.GET.get("school") or "").strip()[:120]
    if school:
        students = students.filter(school_name__icontains=school)
    return render(request, "dashboard/teacher_students.html", {"students": students, "school": school})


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
    except ReviewDataError as error:
        logger.warning("Review data query failed: %s", error.code)
        context["data_error"] = True
    return render(request, "dashboard/teacher_dashboard.html", context)


def _teacher_overview_metrics(records):
    """Return stable, teacher-facing counts from the same latest-row rule as the list."""
    records = tuple(records)
    students = {(item.school_name, item.student_name) for item in records}
    assignments = {item.assignment_key or item.assignment_name for item in records}
    passed = sum(item.status in {"passed", "self_check_passed", "teacher_approved"} for item in records)
    attention = sum(item.status in {"warning", "failed", "error", "needs_manual_review", "self_check_failed", "self_check_warning", "self_check_error", "returned_for_revision"} for item in records)
    score_rates = [100 * item.score / item.max_score for item in records if item.max_score]
    return {
        "submissions": len(records),
        "students": len(students),
        "assignments": len(assignments),
        "passed": passed,
        "attention": attention,
        "average_score": (sum(score_rates) / len(score_rates)) if score_rates else None,
    }


def _identity_key(school, name):
    """学生身份键：学校 + 姓名，统一 strip 后比对。

    v0.7.3：旧逻辑直接用原始字段配对，档案里带尾随空格的学生会被误判成
    「未完成」，进而收到不该发的提醒。这里统一归一。
    """
    return (str(school or "").strip(), str(name or "").strip())


def _day_sort_key(day_key, day_label=""):
    """学习日排序键：day01 < day02 < … < undated/未标注。

    v0.7.3：矩阵列顺序必须稳定，否则第 10 天会排到第 2 天前面，
    老师看表时会误读进度。
    """
    text = str(day_key or "").strip().lower()
    digits = "".join(ch for ch in text if ch.isdigit())
    if text.startswith("day") and digits:
        return (0, int(digits), "")
    if text in {"", "undated", "__all__"}:
        return (2, 0, str(day_label or text))
    return (1, 0, text or str(day_label))


def _scope_students_for_assignment(students, assignment_key):
    """按作业发布对象裁剪学生名单（D-02）。

    返回 (学生列表, 范围说明)。范围说明会展示在教师端，避免老师误以为
    名单里的人是全系统学生。
    """
    key = str(assignment_key or "").strip()
    if not key:
        return students, {"mode": "none", "label": "未选择作业", "school": "", "groups": []}
    assignment = Assignment.objects.filter(assignment_id=key).prefetch_related("target_groups").first()
    if assignment is None and key.isdigit():
        assignment = Assignment.objects.filter(pk=int(key)).prefetch_related("target_groups").first()
    if assignment is None:
        return students, {"mode": "unscoped", "label": "作业未匹配到发布记录", "school": "", "groups": []}
    school = str(assignment.school_name or "").strip()
    groups = [group for group in assignment.target_groups.all() if group.is_active]
    if groups:
        allowed_ids = set()
        for group in groups:
            allowed_ids.update(
                group.members.filter(role=Profile.Role.STUDENT, user__is_active=True)
                .values_list("user_id", flat=True)
            )
        scoped = [item for item in students if item.user_id in allowed_ids]
        # 分组里有但学校字段不一致的，仍以作业学校为准，避免跨校串数据。
        if school:
            scoped = [item for item in scoped if not item.school_name.strip() or item.school_name.strip() == school]
        return scoped, {
            "mode": "groups",
            "label": "按 %d 个分组成员" % len(groups),
            "school": school,
            "groups": [group.name for group in groups],
        }
    if school:
        scoped = [item for item in students if item.school_name.strip() == school]
        return scoped, {"mode": "school", "label": "按学校「%s」" % school, "school": school, "groups": []}
    return students, {"mode": "all", "label": "作业未设置学校，使用全部学生", "school": "", "groups": []}


def _teacher_operations_context(records, *, selected_assignment=""):
    students = list(
        Profile.objects.filter(role=Profile.Role.STUDENT, user__is_active=True)
        .select_related("user")
        .order_by("school_name", "student_name", "user__username")
    )
    # One visible row per homework title: the same work can arrive under several
    # assignment_key values (locally imported MD, retries, renamed files).
    labels = logical_assignment.group_by_title(records)
    assignment_options = sorted(
        ({"key": logical_assignment.logical_key(title, entry["keys"]),
          "name": title,
          "records": entry["records"]}
         for title, entry in labels.items()),
        key=lambda item: item["name"],
    )
    resolved = logical_assignment.resolve(labels, selected_assignment)
    if resolved is None:
        selected_assignment = assignment_options[0]["key"] if assignment_options else ""
        resolved = logical_assignment.resolve(labels, selected_assignment)
    selected = None
    if resolved is not None:
        selected = {"key": selected_assignment, "name": resolved[0], "records": resolved[1]["records"]}

    # D-02：提醒名单必须与作业的发布对象一致，禁止跨学校群发。
    # 规则：有目标分组时按分组成员；无分组时按作业所属学校。
    # 逻辑键先还原成一个真实发布编号，否则会退化成「未匹配到发布记录」。
    scope_key = selected_assignment
    if resolved is not None and scope_key.startswith(logical_assignment.LOGICAL_PREFIX):
        published = sorted(
            key for key in resolved[1]["keys"]
            if Assignment.objects.filter(assignment_id=key).exists()
        )
        if published:
            scope_key = published[0]
    scoped_students, scope = _scope_students_for_assignment(students, scope_key)
    students = scoped_students
    if selected and scope["mode"] == "unscoped":
        # A student-imported MD has no cloud Assignment/audience.  Restrict
        # the comparison to schools that actually submitted this work instead
        # of marking every student in the platform as missing.
        submitted_schools = {record.school_name.strip() for record in selected["records"] if record.school_name.strip()}
        students = [item for item in students if item.school_name.strip() in submitted_schools]
        scope = {
            "mode": "local_md",
            "label": "本地导入作业：按已提交学校的学生名单统计；未发布目标名单，欠交人数仅供参考",
            "school": "、".join(sorted(submitted_schools)),
            "groups": [],
        }

    completed_names = set()
    day_rows = []
    rankings = []
    day_columns = []
    submitted_by_student = {}
    if selected:
        by_day = {}
        by_student = {}
        day_labels = {}
        for record in selected["records"]:
            # ==== v0.7.3 学习日归属归一 begin ====
            # 记录侧与档案侧都先 strip 再比对：老师档案里「张三 」带尾随空格时，
            # 旧逻辑会把他判成「未完成」并给他发提醒。这里统一用 _identity_key。
            identity = _identity_key(record.school_name, record.student_name)
            completed_names.add(identity)
            day_key = str(record.learning_day_key or "").strip()
            day_label = str(record.learning_day_label or "").strip() or day_key or "未标注学习日"
            day_labels.setdefault(day_key, day_label)
            submitted_by_student.setdefault(identity, set()).add(day_key)
            # ==== v0.7.3 学习日归属归一 end ====
            by_day.setdefault(day_label, set()).add(identity)
            earned = 100 * record.score / record.max_score if record.max_score else 0
            by_student.setdefault(identity, []).append(earned)
        day_columns = [
            {"key": key, "label": label}
            for key, label in sorted(day_labels.items(), key=lambda kv: _day_sort_key(kv[0], kv[1]))
        ]
        day_rows = [
            {"label": label, "count": len(names), "names": "、".join(name for _, name in sorted(names))}
            for label, names in sorted(by_day.items())
        ]
        ranking_source = sorted(
            ((sum(scores) / len(scores), school, name) for (school, name), scores in by_student.items()),
            key=lambda row: (-row[0], row[1], row[2]),
        )
        school_positions = {}
        for index, (score, school, name) in enumerate(ranking_source, start=1):
            school_positions[school] = school_positions.get(school, 0) + 1
            rankings.append({
                "overall_rank": index, "school_rank": school_positions[school],
                "school": school, "name": name, "score": score,
            })

    roster = []
    roster_identities = set()
    for profile in students:
        school = profile.school_name.strip()
        name = profile.student_name.strip() or profile.user.get_full_name().strip() or profile.user.username
        roster.append({
            "school": school or "未填写学校",
            "school_key": school,
            "name": name,
            "completed": _identity_key(school, name) in completed_names,
        })
        roster_identities.add(_identity_key(school, name))

    # Legacy/local-MD submissions may predate account creation.  They are
    # real submitted work and must appear in completion counts and day matrix.
    if selected and scope["mode"] == "local_md":
        for school, name in sorted(completed_names - roster_identities):
            roster.append({"school": school or "未填写学校", "school_key": school,
                           "name": name, "completed": True})

    # ==== v0.7.3 学生 × 学习日 完成矩阵 begin ====
    # 多天作业下老师真正要看的不是「谁交过」，而是「谁第几天还没交」。
    day_matrix_rows = []
    missing_by_day = [{"key": col["key"], "label": col["label"], "names": [], "count": 0} for col in day_columns]
    missing_index = {item["key"]: item for item in missing_by_day}
    matrix_cells_total = 0
    matrix_cells_done = 0
    for item in roster:
        done_days = submitted_by_student.get(_identity_key(item["school_key"], item["name"]), set())
        cells = []
        for col in day_columns:
            done = col["key"] in done_days
            cells.append({"key": col["key"], "label": col["label"], "done": done})
            if done:
                matrix_cells_done += 1
            else:
                missing_index[col["key"]]["names"].append(item["name"])
        matrix_cells_total += len(day_columns)
        day_matrix_rows.append({
            "school": item["school"],
            "name": item["name"],
            "cells": cells,
            "done_count": sum(1 for cell in cells if cell["done"]),
            "total_days": len(day_columns),
            "missing_labels": [cell["label"] for cell in cells if not cell["done"]],
        })
    for item in missing_by_day:
        item["count"] = len(item["names"])
        item["names_text"] = "、".join(item["names"])
    day_matrix = {
        "columns": day_columns,
        "rows": day_matrix_rows,
        "multi_day": len(day_columns) > 1,
        "cells_total": matrix_cells_total,
        "cells_done": matrix_cells_done,
        "completion_rate": (100.0 * matrix_cells_done / matrix_cells_total) if matrix_cells_total else None,
        # 只看「有欠交」的学生，避免几十人全列一遍。
        "incomplete_rows": [row for row in day_matrix_rows if row["done_count"] < row["total_days"]],
        "incomplete_count": sum(1 for row in day_matrix_rows if row["done_count"] < row["total_days"]),
    }
    # ==== v0.7.3 学生 × 学习日 完成矩阵 end ====
    notice_stats = {"total": 0, "delivered": 0, "read": 0}
    if selected_assignment:
        notices = StudentNotification.objects.filter(assignment_key=selected_assignment)
        notice_stats = {
            "total": notices.count(),
            "delivered": notices.filter(delivered_at__isnull=False).count(),
            "read": notices.filter(read_at__isnull=False).count(),
        }
    return {
        "assignment_options": assignment_options,
        "selected_key": selected_assignment,
        "selected_name": selected["name"] if selected else "",
        "roster_scope": scope,
        "roster_total": len(roster),
        "completed": [item for item in roster if item["completed"]],
        "missing": [item for item in roster if not item["completed"]],
        "days": day_rows,
        "day_matrix": day_matrix,
        "missing_by_day": missing_by_day,
        "rankings": rankings,
        "notice_stats": notice_stats,
    }


@roles_required(Profile.Role.TEACHER, Profile.Role.ADMIN)
def teacher_analytics(request):
    """数据看板：按学校 / 作业 / 分组分别查看不同口径的数据。"""
    from .analytics import build_analytics

    context = build_analytics(
        school_name=str(request.GET.get("school") or "").strip(),
        assignment_key=str(request.GET.get("assignment") or "").strip(),
        group_id=str(request.GET.get("group") or "").strip(),
    )
    from .group_learning_analytics import build_group_learning_analytics
    context["learning_groups"] = build_group_learning_analytics(
        request,
        selected_group_id=str(request.GET.get("group") or "").strip(),
    )
    return render(request, "dashboard/teacher_analytics.html", context)


@roles_required(Profile.Role.TEACHER, Profile.Role.ADMIN)
def teacher_api_analytics(request):
    from .analytics import build_analytics

    payload = build_analytics(
        school_name=str(request.GET.get("school") or "").strip(),
        assignment_key=str(request.GET.get("assignment") or "").strip(),
        group_id=str(request.GET.get("group") or "").strip(),
    )
    from .group_learning_analytics import build_group_learning_analytics
    payload["learning_groups"] = build_group_learning_analytics(
        request,
        selected_group_id=str(request.GET.get("group") or "").strip(),
    )
    return JsonResponse({"ok": True, "data": payload})


@require_POST
@roles_required(Profile.Role.TEACHER, Profile.Role.ADMIN)
def teacher_reminder_send(request):
    assignment_key = str(request.POST.get("assignment") or "").strip()
    try:
        operations = _teacher_operations_context(
            list_latest_records(settings.REVIEW_DATABASE_PATH),
            selected_assignment=assignment_key,
        )
    except ReviewDataError:
        messages.error(request, "评审数据暂时不可用，提醒没有发送。")
        return redirect("teacher-dashboard")
    if not operations["selected_key"] or operations["selected_key"] != assignment_key:
        messages.error(request, "请选择有效作业后再发送提醒。")
        return redirect("teacher-dashboard")

    custom_message = str(request.POST.get("message") or "").strip()
    if len(custom_message) > 500:
        messages.error(request, "提醒内容不能超过 500 字。")
        return redirect("teacher-reminders")
    audience = str(request.POST.get("audience") or "missing").strip()
    all_students = operations["missing"] + operations["completed"]
    if audience == "all":
        targets = all_students
    elif audience == "selected":
        requested = set(request.POST.getlist("students"))
        targets = [item for item in all_students if f'{item["school"]}|||{item["name"]}' in requested]
    else:
        targets = operations["missing"]
    if not targets:
        messages.info(request, "当前没有符合条件的学生，未发送提醒。")
        return redirect("teacher-reminders")

    message_text = custom_message or f"老师提醒：请尽快完成《{operations['selected_name']}》的学习、自查并提交。"
    today = timezone_now().date().isoformat()
    created = 0
    with transaction.atomic():
        for student in targets:
            school = str(student["school"] or "").strip()
            name = str(student["name"] or "").strip()
            raw_key = f"{today}|{assignment_key}|{school}|{name}|{hashlib.sha256(message_text.encode('utf-8')).hexdigest()}"
            dedupe_key = hashlib.sha256(raw_key.encode("utf-8")).hexdigest()
            _, was_created = StudentNotification.objects.get_or_create(
                dedupe_key=dedupe_key,
                defaults={
                    "notification_id": "N-" + uuid.uuid4().hex[:20],
                    "target_school_name": school,
                    "target_student_name": name,
                    "assignment_key": assignment_key,
                    "assignment_name": operations["selected_name"],
                    "message": message_text,
                    "created_by": request.user,
                },
            )
            created += int(was_created)
    duplicate = len(targets) - created
    if created:
        messages.success(request, f"已向 {created} 名学生发送客户端提醒。")
    if duplicate:
        messages.info(request, f"另有 {duplicate} 名学生今天已经提醒过，未重复发送。")
    target = reverse("teacher-reminders") + "?" + urlencode({"assignment": assignment_key})
    return redirect(target)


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


@roles_required(Profile.Role.TEACHER, Profile.Role.ADMIN)
def teacher_reminder_export(request):
    assignment_key = str(request.GET.get("assignment") or "").strip()
    try:
        operations = _teacher_operations_context(
            list_latest_records(settings.REVIEW_DATABASE_PATH),
            selected_assignment=assignment_key,
        )
    except ReviewDataError:
        return HttpResponse("评审数据暂时不可用。", status=503, content_type="text/plain; charset=utf-8")
    if not operations["selected_key"]:
        return HttpResponse("暂无可导出的作业。", status=400, content_type="text/plain; charset=utf-8")
    response = HttpResponse(content_type="text/csv; charset=utf-8")
    response["Content-Disposition"] = 'attachment; filename="studycheck-reminders.csv"'
    response.write("\ufeff")
    writer = csv.writer(response)
    writer.writerow(["学校", "学生姓名", "作业", "提醒内容", "执行状态"])
    for student in operations["missing"]:
        writer.writerow([
            student["school"], student["name"], operations["selected_name"],
            f"请尽快完成《{operations['selected_name']}》并提交。", "待发送",
        ])
    return response


def _feedback_status(feedback: TeacherFeedback | None) -> str:
    return feedback.decision if feedback is not None else "none"


def _reviewer_display(feedback: TeacherFeedback | None) -> str:
    if feedback is None:
        return ""
    profile = getattr(feedback.reviewer, "profile", None)
    return str(getattr(profile, "student_name", "") or feedback.reviewer.get_full_name() or feedback.reviewer.get_username()).strip()


def _composite_score(ai_score, teacher_score, ai_weight_percent, *, max_score=None):
    # 与 grading._composite 同一套算法：直接委托，避免两边各写一份后漂移
    # （曾出现列表页与批量评分页对同一提交显示不同最终分的问题）。
    # ==== v0.7.2 分数口径归一 begin ====
    # max_score 透传给 grading._composite，由它把 AI 原始分折算成百分制；
    # 这里不做二次归一，避免重复折算。
    result = grading._composite(ai_score, teacher_score, ai_weight_percent, max_score=max_score)
    # ==== v0.7.2 分数口径归一 end ====
    return result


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
    feedback_form = TeacherFeedbackForm() if role_for_user(request.user) in {Profile.Role.TEACHER, Profile.Role.ADMIN} else None
    return render(
        request,
        "dashboard/submission_detail.html",
        {
            "record": record,
            "data_error": False,
            "versions": versions,
            "feedback_history": feedback_history,
            "feedback_form": feedback_form,
        },
    )


@roles_required(Profile.Role.TEACHER, Profile.Role.ADMIN)
def submission_feedback(request, submission_id):
    if request.method != "POST":
        return redirect("submission-detail", submission_id=submission_id)
    try:
        record = get_record(settings.REVIEW_DATABASE_PATH, submission_id)
    except ReviewDataError:
        record = None
    if record is None:
        raise Http404
    form = TeacherFeedbackForm(request.POST)
    if form.is_valid():
        feedback = form.save(commit=False)
        feedback.review_record_id = record.id
        feedback.school_name = record.school_name
        feedback.student_name = record.student_name
        feedback.assignment_name = record.assignment_name
        feedback.reviewer = request.user
        versions = list_submission_versions(
            settings.REVIEW_DATABASE_PATH,
            school_name=record.school_name,
            assignment_key=record.assignment_key,
            student_id=record.student_id,
        ) if record.student_id else ()
        if versions:
            feedback.submission_id = versions[-1].submission_id
        feedback.student_id = record.student_id
        feedback.assignment_key = record.assignment_key
        feedback.override_status = (
            "teacher_approved"
            if feedback.decision == TeacherFeedback.Decision.APPROVED
            else "returned_for_revision"
        )
        feedback.override_reason = feedback.comment
        # ==== v0.7.2 分数口径归一 begin ====
        feedback.final_score = _composite_score(
            record.score, feedback.teacher_score, feedback.ai_weight_percent,
            max_score=record.max_score,
        )
        # ==== v0.7.2 分数口径归一 end ====
        feedback.save()
        messages.success(request, "教师结论已保存并进入审计历史。")
    else:
        messages.error(request, "反馈未保存：退回时必须填写具体原因。")
    return redirect("submission-detail", submission_id=submission_id)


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


@login_required
def submission_attachment(request, submission_id, attachment_id):
    try:
        record = get_record(settings.REVIEW_DATABASE_PATH, submission_id)
    except ReviewDataError as error:
        logger.warning("Review data query failed while reading attachment: %s", error.code)
        raise Http404 from error
    if record is None:
        raise Http404

    _require_record_access(request.user, record)
    try:
        attachment = get_attachment(settings.REVIEW_DATABASE_PATH, attachment_id)
    except ReviewDataError as error:
        logger.warning("Attachment data query failed: %s", error.code)
        raise Http404 from error
    if attachment is None or attachment.review_result_id != record.id:
        raise Http404
    if attachment.content_type not in SAFE_IMAGE_CONTENT_TYPES:
        raise Http404

    storage_root = settings.SUBMISSION_FILES_DIR.resolve()
    file_path = (storage_root / attachment.stored_name).resolve()
    try:
        file_path.relative_to(storage_root)
    except ValueError as error:
        raise Http404 from error
    if not file_path.is_file():
        raise Http404

    response = FileResponse(
        file_path.open("rb"),
        as_attachment=False,
        filename=attachment.original_name,
        content_type=attachment.content_type,
    )
    response["X-Content-Type-Options"] = "nosniff"
    return response


# ==== doubao assignment_delivery begin ====
# ---------------------------------------------------------------------------
# Teacher assignment rule delivery: versioned snapshots + student-facing JSON API.
# The student API is unauthenticated GET on purpose: the desktop client has no
# Django session, and every response is already scoped to published assignments
# matching the student's school/class read from the read-only review DB.
# ---------------------------------------------------------------------------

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


def _student_rule_snapshot(snapshot: dict) -> dict:
    """Create a student-safe copy; immutable teacher snapshots stay untouched."""
    return student_view.student_rule_snapshot(snapshot)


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


def timezone_now():
    # Kept as a small seam for deterministic isolated tests.
    from django.utils import timezone as django_timezone
    return django_timezone.now()


def _resolve_student_scope(student_id: str, school_name: str = ""):
    """Read-only: resolve (school_name, class_name) for a student_id from review DB.

    Returns None when the student cannot be resolved (missing DB / missing
    student_id column / no row) — callers treat that as "no visible assignments".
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
            if "student_id" not in columns:
                return None
            class_expr = "class_name" if "class_name" in columns else "''"
            row = conn.execute(
                f"""SELECT school_name, {class_expr} AS class_name
                    FROM review_results WHERE student_id = ?
                    ORDER BY updated_at DESC LIMIT 1""",
                (student_id,),
            ).fetchone()
    except sqlite3.Error:
        return None
    if row is None:
        return None
    return str(row[0] or "").strip(), str(row[1] or "").strip()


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


def _assignment_public_dict(assignment: Assignment) -> dict:
    # The API passes the whole snapshot through; unknown extra keys added later
    # are ignored by older clients (backward compatible by design).
    return _student_rule_snapshot(_rule_snapshot(assignment))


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
        _assignment_public_dict(assignment)
        for assignment in Assignment.objects.filter(status=Assignment.Status.PUBLISHED).order_by("-priority", "deadline_at", "-updated_at")
        if _assignment_visible_to_student(assignment, school_name, class_name, profile) and _assignment_is_open(assignment)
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
        or not _assignment_is_open(assignment)
    ):
        return _api_error("assignment_not_found", "作业不存在、未发布或不在你的班级范围。", 404)
    return _api_json(_assignment_public_dict(assignment))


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


@roles_required(Profile.Role.TEACHER, Profile.Role.ADMIN)
def teacher_assignment_publish(request, assignment_id):
    assignment = get_object_or_404(Assignment, pk=assignment_id)
    if request.method == "POST":
        assignment.status = Assignment.Status.PUBLISHED
        assignment.save(update_fields=["status", "updated_at"])
        _ensure_assignment_snapshot(assignment, created_by=request.user)
        messages.success(request, f"作业 {assignment.assignment_id} 已发布（任务 v{assignment.task_version}）。")
    return redirect("teacher-assignments")


@roles_required(Profile.Role.TEACHER, Profile.Role.ADMIN)
def teacher_assignment_close(request, assignment_id):
    assignment = get_object_or_404(Assignment, pk=assignment_id)
    if request.method == "POST":
        assignment.status = Assignment.Status.CLOSED
        assignment.save(update_fields=["status", "updated_at"])
        messages.success(request, f"作业 {assignment.assignment_id} 已关闭；学生端不再显示，历史提交仍可查询。")
    return redirect("teacher-assignments")
# ==== doubao assignment_delivery end ====


# ==== v0.7.0 P1 begin ====
# ---------------------------------------------------------------------------
# 发布作业向导 / 通知中心 / 作业版本历史 / 教师批量评分
# 视图只做搬运：取参数 → 调 service → 渲染或返回 JSON。
# 所有判断逻辑都在 audience / wizard / notifications / versions / grading 里，
# 方便脱离 HTTP 单测。
# ---------------------------------------------------------------------------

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
    status = 200 if result.get("ok") else 400
    return JsonResponse(result, status=status)


@roles_required(Profile.Role.TEACHER, Profile.Role.ADMIN)
def teacher_versions(request, assignment_id):
    """作业版本历史页。"""
    assignment = get_object_or_404(
        Assignment.objects.prefetch_related("versions"), pk=assignment_id
    )
    data = version_history.build_history(assignment)
    data["recent"] = version_history.recent_changes()
    return render(request, "dashboard/teacher_versions.html", data)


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


# ==== v0.7.1 教学报表 begin ====
def _report_scope(request):
    """报表筛选条件：学校 / 作业 / 分组 / 学习日，四个都可以为空。"""
    return {
        "school_name": str(request.GET.get("school") or "").strip(),
        "assignment_key": str(request.GET.get("assignment") or "").strip(),
        "group_id": str(request.GET.get("group") or "").strip(),
        "learning_day_key": str(request.GET.get("day") or "").strip(),
    }


@roles_required(Profile.Role.TEACHER, Profile.Role.ADMIN)
def teacher_reports(request):
    """教学报表：完成率、常见错误、评分偏差、异常学生、按薄弱点补发。"""
    from . import reports as teaching_reports

    context = teaching_reports.build_reports(**_report_scope(request))
    context["can_export"] = True
    return render(request, "dashboard/teacher_reports.html", context)


@require_GET
@roles_required(Profile.Role.TEACHER, Profile.Role.ADMIN)
def teacher_api_reports(request):
    from . import reports as teaching_reports

    return JsonResponse({"ok": True, "data": teaching_reports.build_reports(**_report_scope(request))})


@require_GET
@roles_required(Profile.Role.TEACHER, Profile.Role.ADMIN)
def teacher_reports_export(request):
    """按当前筛选维度导出 xlsx（缺 openpyxl 时降级为 CSV，不报错）。"""
    from urllib.parse import quote

    from . import reports as teaching_reports

    payload = teaching_reports.build_reports(**_report_scope(request))
    content, content_type, suffix = teaching_reports.export_workbook(payload)
    response = HttpResponse(content, content_type=content_type)
    filename = f"StudyCheck-教学报表{suffix}"
    # 文件名含中文，用 RFC 5987 编码，否则部分浏览器会把名字截成一串下划线
    response["Content-Disposition"] = f"attachment; filename*=UTF-8''{quote(filename)}"
    return response


@require_POST
@roles_required(Profile.Role.TEACHER, Profile.Role.ADMIN)
def teacher_api_reports_reassign(request):
    """按薄弱点补发任务。

    安全约束：**只允许发给该薄弱点真实涉及的学生**。前端传来的学生名单会
    与重新计算出的候选名单取交集，交集为空就拒绝——不能因为改一个请求体
    就把作业发给不相干的学生。
    """
    from . import reports as teaching_reports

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

    profiles = [
        profile for profile in Profile.objects.filter(
            role=Profile.Role.STUDENT, user__is_active=True,
            school_name__in=sorted({item[0] for item in allowed}),
        ).select_related("user")
        if ((profile.school_name or "").strip(), (profile.student_name or "").strip()) in allowed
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
# ==== v0.7.1 教学报表 end ====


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
    from .models import StudentGroup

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


@require_POST
@roles_required(Profile.Role.TEACHER, Profile.Role.ADMIN)
def teacher_resubmit_decide(request, request_id):
    decision = str(request.POST.get("decision") or "").strip()
    note = str(request.POST.get("teacher_note") or "").strip()
    try:
        resubmit_store.decide_request(
            settings.REVIEW_DATABASE_PATH,
            request_id=request_id,
            decision=decision,
            teacher_name=request.user.get_username(),
            teacher_note=note,
        )
        messages.success(request, "已批准补交窗口。" if decision == "approved" else "已拒绝补交申请。")
    except (resubmit_store.ResubmitError, OSError, sqlite3.Error) as exc:
        messages.error(request, f"审批失败：{exc}")
    return redirect("teacher-resubmit-requests")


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


@require_POST
@roles_required(Profile.Role.TEACHER, Profile.Role.ADMIN)
def teacher_plan_item_update(request, batch_id, item_id):
    """教师微调单条计划项的时间：要同时过「同批次不重叠」和「不撞课表」两关。"""
    database = settings.REVIEW_DATABASE_PATH
    plan_date = str(request.POST.get("plan_date") or "").strip()
    start = str(request.POST.get("start") or "").strip()
    end = str(request.POST.get("end") or "").strip()
    try:
        plan_store.init_tables(database)
        detail = plan_store.get_batch(database, batch_id)
        if not detail:
            raise plan_store.PlanError("NOT_FOUND", "方案不存在。")
        items = [item for item in plan_store.items_for_batch(database, batch_id) if item["item_id"] == item_id]
        if not items:
            raise plan_store.PlanError("NOT_FOUND", "这条计划不属于该方案。")
        target = items[0]
        # 课表冲突检查：教师手改时间最容易排到学生上课时段。
        schedule = schedule_store.get_schedule(
            database, student_name=target["student_name"], school_name=target["school_name"],
        )
        if schedule:
            from datetime import date as _date

            weekday = _date.fromisoformat(plan_date).isoweekday()
            busy = schedule_board.busy_blocks(schedule.get("payload") or {}, weekday, week=int(detail["week"]))
            begin = plan_store.clock_minutes(start)
            finish = plan_store.clock_minutes(end)
            if begin is not None and finish is not None:
                for busy_start, busy_end in busy:
                    if begin < busy_end and busy_start < finish:
                        raise plan_store.PlanError(
                            "SCHEDULE_CONFLICT",
                            f"这个时段学生有课（{busy_start // 60:02d}:{busy_start % 60:02d}"
                            f"–{busy_end // 60:02d}:{busy_end % 60:02d}），换一个时间。",
                        )
        plan_store.update_item(database, item_id=item_id, plan_date=plan_date, start=start, end=end)
        messages.success(request, "已调整这条计划的时间。")
    except plan_store.PlanError as exc:
        messages.error(request, f"调整失败：{exc}")
    except (ValueError, OSError, sqlite3.Error) as exc:
        messages.error(request, f"调整失败：{exc}")
    return redirect(f"{reverse('teacher-plans')}?batch={batch_id}")


@require_POST
@roles_required(Profile.Role.TEACHER, Profile.Role.ADMIN)
def teacher_plan_set_status(request, batch_id):
    status = str(request.POST.get("status") or "").strip()
    try:
        updated = plan_store.set_status(settings.REVIEW_DATABASE_PATH, batch_id=batch_id, status=status)
        messages.success(request, "方案已发布，学生端可以看到自己的计划。" if status == "published" else "方案状态已更新。")
        if status == "published":
            # 发布后记一条通知：教师能在通知中心看到「这次发给了谁」，学生端靠方案本身。
            detail = plan_store.get_batch(settings.REVIEW_DATABASE_PATH, batch_id) or {}
            recipients = [
                {"student_name": item["student_name"], "school_name": item["school_name"]}
                for item in detail.get("students", [])
            ]
            result = notification_center.notify_plan_published(
                batch={**updated, "item_count": detail.get("item_count", updated.get("item_count", 0))},
                recipients=recipients,
                user=request.user,
            )
            if result.get("created"):
                messages.info(request, f"已生成 {result['created']} 条发布通知。")
    except (plan_store.PlanError, OSError, sqlite3.Error) as exc:
        messages.error(request, f"更新失败：{exc}")
    return redirect(f"{reverse('teacher-plans')}?batch={batch_id}")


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
    status = 200 if result.get("ok") else 400
    return JsonResponse(result, status=status)
# ==== v0.7.0 P1 end ====
