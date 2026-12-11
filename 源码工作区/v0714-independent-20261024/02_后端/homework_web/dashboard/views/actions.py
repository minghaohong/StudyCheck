"""表单动作：POST 提交后跳转（发布、状态流转、反馈保存等）。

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
    _composite_score,
    _ensure_assignment_snapshot,
    _report_scope,
    _teacher_operations_context,
    timezone_now,
)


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
        # SC-01b：发提醒成功记一条操作日志。
        from ..admin_audit import log_admin_action

        log_admin_action(
            operator=request.user,
            action="reminder_send",
            target_label=f"提醒：{operations['selected_name']}",
            reason="",
            detail={"created": created, "duplicate": duplicate, "assignment": assignment_key},
            request=request,
        )
        messages.success(request, f"已向 {created} 名学生发送客户端提醒。")
    if duplicate:
        messages.info(request, f"另有 {duplicate} 名学生今天已经提醒过，未重复发送。")
    target = reverse("teacher-reminders") + "?" + urlencode({"assignment": assignment_key})
    return redirect(target)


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
    # 表单必须拿到同一份量表，否则后端会把 rubric_score_* 当成未知字段忽略，
    # 教师看到的分项白填，total 又回到前端传来的值——等于没做校验。
    form = TeacherFeedbackForm(
        request.POST,
        rubric_items=rubric.items_for_assignment_key(record.assignment_key),
    )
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


@require_GET
@roles_required(Profile.Role.TEACHER, Profile.Role.ADMIN)
def teacher_reports_export(request):
    """按当前筛选维度导出 xlsx（缺 openpyxl 时降级为 CSV，不报错）。"""
    from urllib.parse import quote

    from .. import reports as teaching_reports

    payload = teaching_reports.build_reports(**_report_scope(request))
    content, content_type, suffix = teaching_reports.export_workbook(payload)
    response = HttpResponse(content, content_type=content_type)
    filename = f"StudyCheck-教学报表{suffix}"
    # 文件名含中文，用 RFC 5987 编码，否则部分浏览器会把名字截成一串下划线
    response["Content-Disposition"] = f"attachment; filename*=UTF-8''{quote(filename)}"
    return response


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
