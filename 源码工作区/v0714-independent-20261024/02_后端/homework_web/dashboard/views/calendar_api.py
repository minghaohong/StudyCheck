# -*- coding: utf-8 -*-
"""学习日历 / 截止总览（0.15.0 第一批 O4）：只读聚合，不写库。

接口二选一的决定：选 (a) 新增轻量聚合接口，不选 (b) 前端拼两份已有数据。

为什么必须选 (a)：``GET /api/assignments/`` 在服务端先过
``_assignment_is_open``——已过截止日的必修任务根本不在那个列表里，
前端拼 ``my-claims + assignments`` 永远拼不出“已逾期的必修任务”，
而日历的硬要求就是“已逾期的标出”。只有服务端能列出逾期的必修任务。
另外去重（同一任务既在认领里又在任务列表里）与可见性判定本来就在
服务端，前端再拼一遍只是重复造口径。

新增接口（只读、只新增）：
- ``GET /api/student/calendar/``：只返回该学生自己的截止（读口径与
  ``GET /api/library/my-claims/`` 完全一致：``student_id`` +
  ``school_name`` 查询参数，复用 ``library_api._read_scope``）。
- ``GET /api/teacher/calendar/``：教师/管理员看全班截止分布（复用
  ``library_admin`` 同款 ``roles_required(TEACHER, ADMIN)``，会话鉴权；
  可选 ``?school_name=`` 过滤）。

截止日以哪个字段为准（已读代码确认）：
- 认领建的 Assignment 与 ClaimRecord 各有一份 ``deadline_at``；两次延期
  路径（``library_api.claim_extend`` 首次自动延期、
  ``library_admin.extend_decide`` 二次审批通过）都在同一事务内把两处
  同步成同一个值（0.14.0 提交 0d470c6）。展示用 ``Assignment.deadline_at``
  （任务列表判开放用的就是它）；无 Assignment 的待确认认领（``assignment``
  为空）才用 ``ClaimRecord.deadline_at``。响应里同时回 ``deadline_at`` 与
  ``claim_deadline_at``，两处万一不一致也能看出来。
- 没有结构化的“答辩日”字段：``LibraryItem.defense_note`` 是自由文本、
  ``ClaimRecord.defense_partner`` 是人名，日历只排截止日；答辩说明原文
  放在条目里展示，不编造日期。

收录规则（只读已有数据，不碰任何口径、不改任何数据）：
- 学生端：① 该生状态为进行中（active / extended）或已逾期（overdue）
  的认领；② 该生可见、状态 PUBLISHED、有截止日的下发任务（未认领的才
  单独立一条，认领过的只留认领那条，不重复算）。不收：已退回/已放弃/
  已完成的认领、CLOSED / DRAFT 的作业、无截止日的作业。去重键取全部
  认领（任何状态）的 Assignment：已完成认领建的作业仍是 PUBLISHED，
  不能再以“下发任务”单独立一条重新出现。
- 教师端：全部 PUBLISHED 且有截止日的作业 + 全部进行中/已逾期的认领。
- 分组按服务端本地日期（``timezone.localtime``，与 Django ``TIME_ZONE``
  一致）；``is_overdue`` = 截止日 < 今天；``is_soon`` = 0 <= 距今天 <= 3 天
  （临近 3 天标红）；``is_upcoming`` = 还没开放 / 还没到开始时间。
- 不新增表、不加迁移、不改现有表与接口；旧客户端对着新后台照常工作
  （新路由只加在 ``urls.py`` 末尾，旧路由一行不动）。

借鉴（只借思路，不抄代码）：Open edX Dates 页——“一张总览汇总全部日期，
按日期排布、点某天看到当天要交什么”。Open edX 是 AGPL v3，见 BORROW.md；
本文件全部自己写。
"""
from __future__ import annotations

from django.utils import timezone
from django.views.decorators.http import require_GET

from accounts.models import Profile
from ..access import roles_required
from ..library_claims import ACTIVE_CLAIM_STATUSES
from ..models import Assignment, ClaimRecord
from .api import (
    _api_json,
    _assignment_visible_to_student,
)
from .common import timezone_now
from .library_api import _read_scope

# 临近标红窗口：截止日在今天起 3 天内（含今天）标红。
SOON_DAYS = 3

# 进行中认领 + 已逾期认领参与日历；已完成/已退回/已放弃不显示。
CALENDAR_CLAIM_STATUSES = ACTIVE_CLAIM_STATUSES + (ClaimRecord.Status.OVERDUE,)


def _deadline_date(deadline_at):
    """截止时间按服务端本地日期归组（与 Django TIME_ZONE 一致）。"""
    return timezone.localtime(deadline_at).date()


def _day_flags(deadline_date, today):
    """(是否已逾期，是否临近 3 天，距今天数）。已逾期不算临近。"""
    days_until = (deadline_date - today).days
    is_overdue = days_until < 0
    is_soon = 0 <= days_until <= SOON_DAYS
    return is_overdue, is_soon, days_until


def _entry(*, title, deadline_at, source, status, status_label, today,
           assignment_id=None, claim_id=None, course_key="",
           claim_deadline_at=None, opens_at=None, start_at=None,
           student_id="", school_name="", defense_note="",
           defense_partner="", extended_times=0, priority=None):
    deadline_date = _deadline_date(deadline_at)
    is_overdue, is_soon, days_until = _day_flags(deadline_date, today)
    is_upcoming = False
    if opens_at is not None and timezone_now() < opens_at:
        is_upcoming = True
    if start_at is not None and timezone_now() < start_at:
        is_upcoming = True
    return {
        "assignment_id": assignment_id,
        "claim_id": claim_id,
        "title": title,
        "course_key": course_key,
        "source": source,  # "claim" 自选认领 / "assigned" 下发必修
        "status": status,
        "status_label": status_label,
        "deadline_at": deadline_at.isoformat(),
        "deadline_date": deadline_date.isoformat(),
        "claim_deadline_at": claim_deadline_at.isoformat() if claim_deadline_at else None,
        "student_id": student_id,
        "school_name": school_name,
        "defense_note": defense_note,
        "defense_partner": defense_partner,
        "extended_times": extended_times,
        "priority": priority,
        "is_overdue": is_overdue,
        "is_soon": is_soon,
        "is_upcoming": is_upcoming,
        "days_until": days_until,
    }


def _group_entries(entries, today):
    """按截止日分组升序；每天带计数（总数/已逾期/临近）。"""
    by_date = {}
    for entry in entries:
        by_date.setdefault(entry["deadline_date"], []).append(entry)
    days = []
    for date in sorted(by_date):
        day_entries = sorted(
            by_date[date],
            key=lambda item: (item["deadline_at"], item["title"]),
        )
        days.append({
            "date": date,
            "count": len(day_entries),
            "overdue_count": sum(1 for item in day_entries if item["is_overdue"]),
            "soon_count": sum(1 for item in day_entries if item["is_soon"]),
            "entries": day_entries,
        })
    return days


def _student_entries(student_id, school_name, class_name, profile, today):
    """该学生日历的全部条目：认领（去重后）+ 未认领的下发任务。"""
    # 去重键取全部认领（任何状态）的 Assignment：已完成/已退回/已放弃的认领
    # 本身不进日历，但它建的 Assignment 仍是 PUBLISHED，不能再以“下发任务”
    # 单独立一条（否则已完成的任务会以必修身份重新出现）。
    all_claims = list(
        ClaimRecord.objects.filter(
            student_id=student_id,
            school_name=school_name,
        ).select_related("library_item", "assignment").order_by("deadline_at")
    )
    claimed_assignment_pks = {
        claim.assignment.pk for claim in all_claims if claim.assignment is not None
    }
    claims = [claim for claim in all_claims if claim.status in CALENDAR_CLAIM_STATUSES]
    entries = []
    for claim in claims:
        assignment = claim.assignment
        if assignment is not None and assignment.status == Assignment.Status.CLOSED:
            continue  # 退回后作业已关，防御性跳过（认领状态本身也已翻走）。
        # 展示截止以 Assignment.deadline_at 为准（两处延期同步后一致）；
        # 无作业的待确认认领用 ClaimRecord.deadline_at。
        deadline_at = None
        if assignment is not None and assignment.deadline_at is not None:
            deadline_at = assignment.deadline_at
        else:
            deadline_at = claim.deadline_at
        item = claim.library_item
        entries.append(_entry(
            title=item.title,
            deadline_at=deadline_at,
            source="claim",
            status=claim.status,
            status_label=claim.get_status_display(),
            today=today,
            assignment_id=assignment.assignment_id if assignment else None,
            claim_id=claim.claim_id,
            course_key=item.course_key,
            claim_deadline_at=claim.deadline_at,
            start_at=claim.start_at,
            student_id=claim.student_id,
            school_name=claim.school_name,
            defense_note=item.defense_note or "",
            defense_partner=claim.defense_partner or "",
            extended_times=claim.extended_times,
        ))
    for assignment in Assignment.objects.filter(
        status=Assignment.Status.PUBLISHED,
        deadline_at__isnull=False,
    ).order_by("deadline_at"):
        if assignment.pk in claimed_assignment_pks:
            continue  # 认领过的只留认领那条，不重复算。
        if not _assignment_visible_to_student(assignment, school_name, class_name, profile):
            continue
        entries.append(_entry(
            title=assignment.title,
            deadline_at=assignment.deadline_at,
            source="assigned",
            status=assignment.status,
            status_label=assignment.get_status_display(),
            today=today,
            assignment_id=assignment.assignment_id,
            claim_id=None,
            course_key="",
            claim_deadline_at=None,
            opens_at=assignment.opens_at,
            student_id=student_id,
            school_name=school_name,
            priority=assignment.priority,
        ))
    entries.sort(key=lambda item: (item["deadline_at"], item["title"]))
    return entries


@require_GET
def student_calendar(request):
    """GET /api/student/calendar/：只返回该学生自己的截止日历。"""
    scope, error = _read_scope(request)
    if error is not None:
        return error
    student_id, school_name, class_name = scope
    today = timezone.localtime(timezone_now()).date()
    if school_name == "":
        # _read_scope 的口径：查无此人时学校为空串，调用方按空结果返回
        # （与 api_assignment_list 一致），不 404、不泄露存在性。
        return _api_json({
            "student_id": student_id,
            "today": today.isoformat(),
            "days": [],
            "total": 0,
        })
    profile = Profile.objects.filter(
        role=Profile.Role.STUDENT,
        school_name=school_name,
        student_name=student_id,
        user__is_active=True,
    ).first()
    entries = _student_entries(student_id, school_name, class_name, profile, today)
    return _api_json({
        "student_id": student_id,
        "today": today.isoformat(),
        "days": _group_entries(entries, today),
        "total": len(entries),
    })


@require_GET
@roles_required(Profile.Role.TEACHER, Profile.Role.ADMIN)
def teacher_calendar(request):
    """GET /api/teacher/calendar/：全班截止分布（教师/管理员，会话鉴权）。

    可选 ``?school_name=`` 过滤一所学校；不传则看全部。
    认领条目带学生姓名与学校；下发任务是面向班级/学校的，条目带学校与
    适用对象（``Assignment.audience`` 在标题里不重复，这里不另展开）。
    每天的 ``claim_count`` / ``assigned_count`` 分开计，不混成一个数。
    """
    school_filter = str(request.GET.get("school_name") or "").strip()
    today = timezone.localtime(timezone_now()).date()
    claims_qs = ClaimRecord.objects.filter(
        status__in=CALENDAR_CLAIM_STATUSES,
    ).select_related("library_item", "assignment").order_by("deadline_at")
    assignments_qs = Assignment.objects.filter(
        status=Assignment.Status.PUBLISHED,
        deadline_at__isnull=False,
    ).order_by("deadline_at")
    if school_filter:
        claims_qs = claims_qs.filter(school_name=school_filter)
        assignments_qs = assignments_qs.filter(school_name=school_filter)
    entries = []
    # 去重键取全部认领（任何状态）的 Assignment（学生端同款原因：已完成的
    # 认领不进日历，但它建的 Assignment 仍是 PUBLISHED，不能再单独立一条）。
    all_claims_qs = ClaimRecord.objects.exclude(assignment__isnull=True)
    if school_filter:
        all_claims_qs = all_claims_qs.filter(school_name=school_filter)
    claimed_assignment_pks = set(all_claims_qs.values_list("assignment_id", flat=True))
    for claim in claims_qs:
        assignment = claim.assignment
        if assignment is not None and assignment.status == Assignment.Status.CLOSED:
            continue
        deadline_at = None
        if assignment is not None and assignment.deadline_at is not None:
            deadline_at = assignment.deadline_at
        else:
            deadline_at = claim.deadline_at
        item = claim.library_item
        entries.append(_entry(
            title=item.title,
            deadline_at=deadline_at,
            source="claim",
            status=claim.status,
            status_label=claim.get_status_display(),
            today=today,
            assignment_id=assignment.assignment_id if assignment else None,
            claim_id=claim.claim_id,
            course_key=item.course_key,
            claim_deadline_at=claim.deadline_at,
            start_at=claim.start_at,
            student_id=claim.student_id,
            school_name=claim.school_name,
            defense_note=item.defense_note or "",
            defense_partner=claim.defense_partner or "",
            extended_times=claim.extended_times,
        ))
    for assignment in assignments_qs:
        if assignment.pk in claimed_assignment_pks:
            continue
        entries.append(_entry(
            title=assignment.title,
            deadline_at=assignment.deadline_at,
            source="assigned",
            status=assignment.status,
            status_label=assignment.get_status_display(),
            today=today,
            assignment_id=assignment.assignment_id,
            claim_id=None,
            course_key="",
            claim_deadline_at=None,
            opens_at=assignment.opens_at,
            student_id="",
            school_name=assignment.school_name,
            priority=assignment.priority,
        ))
    entries.sort(key=lambda item: (item["deadline_at"], item["title"]))
    days = _group_entries(entries, today)
    for day in days:
        day["claim_count"] = sum(1 for item in day["entries"] if item["source"] == "claim")
        day["assigned_count"] = sum(1 for item in day["entries"] if item["source"] == "assigned")
    return _api_json({
        "school_name": school_filter,
        "today": today.isoformat(),
        "days": days,
        "total": len(entries),
    })
