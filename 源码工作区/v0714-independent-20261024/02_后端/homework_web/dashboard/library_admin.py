# -*- coding: utf-8 -*-
"""教师端学习库管理（0.14.0 Phase 1 新增）：上架管理 + 认领清单 + 二次延期审批。

只做加法：新文件，复用 ``teacher/resubmit-requests/`` 的列表形态，
不复用其路由与视图。三个页面均要求教师/管理员角色
（``roles_required`` 同 ``md_library.approve`` 的用法）。

关键点：**上架 ≠ 发布**。发布是定向下发（现有 ``publish()``）；上架是
放进库里等学生自己来领。同一份 MD 可以既发布给必修班级、又上架供自选，
两者是两条记录，不互相覆盖。上架只接受已核验通过（``APPROVED``）的 MD；
缺失字段（难度/答辩/适用人群/期限）在这里补，不改 MD 正文。
下架后不再可领，已领的不受影响。
"""
from __future__ import annotations

import calendar as _calendar_mod
import json
from datetime import date, timedelta
from urllib.parse import urlencode

from django.contrib import messages
from django.db import IntegrityError, transaction
from django.db.models import Count, Q
from django.shortcuts import get_object_or_404, redirect, render
from django.utils.dateparse import parse_datetime
from django.views.decorators.http import require_POST

from accounts.models import Profile
from .access import roles_required
from .badges import award_badges_for_student, ensure_default_definitions
from .library_claims import AUTO_EXTEND_DAYS, CLAIM_DAY_CHOICES, next_library_item_id
from .library_progress import build_library_item_progress, build_library_progress
from .direct_assignment_progress import build_direct_assignment_progress, build_direct_progress, direct_assignments
from .models import Assignment, BadgeDefinition, ClaimRecord, LibraryItem, MarkdownLibraryItem, StudentBadge
from .views.common import timezone_now

TEMPLATE = "dashboard/teacher_library.html"


def _parse_int(raw, *, default=None):
    try:
        return int(str(raw or "").strip())
    except (TypeError, ValueError):
        return default


def _format_calendar_deadline(raw):
    """日历详情只显示到分钟的本地时间：2026-12-07T08:42:39.048116+00:00 -> 2026-12-07 16:42。

    必须是本地时间：分组按 ``timezone.localtime``（TIME_ZONE）算日，
    直接 strftime 一个 UTC 时间会在跨日时段与所在分组差一天（D3）。
    """
    from django.utils import timezone

    text = str(raw or "").strip()
    if not text:
        return text
    parsed = parse_datetime(text)
    if parsed is None:
        return text
    if parsed.tzinfo is not None:
        parsed = timezone.localtime(parsed)
    return parsed.strftime("%Y-%m-%d %H:%M")


def _pending_extend_claims():
    """待审批的二次延期申请（进行中且 progress_snapshot 里有待批请求）。"""
    result = []
    for claim in ClaimRecord.objects.filter(
        status__in=(ClaimRecord.Status.ACTIVE, ClaimRecord.Status.EXTENDED),
    ).select_related("library_item", "assignment").order_by("deadline_at"):
        pending = (claim.progress_snapshot or {}).get("pending_extend_request")
        if isinstance(pending, dict):
            result.append((claim, pending))
    return result


@roles_required(Profile.Role.TEACHER, Profile.Role.ADMIN)
def library_manage(request):
    """上架管理：选 MD、填字段、上架/下架。"""
    if request.method == "POST":
        action = str(request.POST.get("action") or "").strip()
        if action == "toggle":
            item = get_object_or_404(LibraryItem, pk=_parse_int(request.POST.get("item_id"), default=0))
            item.status = (
                LibraryItem.Status.DELISTED
                if item.status == LibraryItem.Status.LISTED
                else LibraryItem.Status.LISTED
            )
            if item.status == LibraryItem.Status.LISTED:
                item.published_by = request.user
                item.published_at = timezone_now()
                item.save(update_fields=["status", "published_by", "published_at"])
            else:
                item.save(update_fields=["status"])
            messages.success(request, "《%s》已%s。" % (item.title, item.get_status_display()))
            return redirect("teacher-library")
        if action == "toggle_unlock":
            item = get_object_or_404(LibraryItem, pk=_parse_int(request.POST.get("item_id"), default=0))
            item.sequential_unlock = not item.sequential_unlock
            item.save(update_fields=["sequential_unlock"])
            messages.success(request, "《%s》闯关模式已%s。" % (item.title, "开启" if item.sequential_unlock else "关闭"))
            return redirect("teacher-library")
        if action == "create":
            md_item = MarkdownLibraryItem.objects.filter(
                pk=_parse_int(request.POST.get("source_md_id"), default=0)
            ).first()
            title = str(request.POST.get("title") or "").strip()[:160]
            course_key = str(request.POST.get("course_key") or "").strip()[:120]
            default_days = _parse_int(request.POST.get("default_days"), default=14)
            difficulty = str(request.POST.get("difficulty") or "未分档").strip()
            if md_item is None:
                messages.error(request, "请先选择一份 MD。")
            elif md_item.status != MarkdownLibraryItem.Status.APPROVED:
                messages.error(request, "该 MD 尚未标记可下发，请先走 MD 库的复核与远端核对。")
            elif not title or not course_key:
                messages.error(request, "展示标题与课程包标识必填。")
            elif default_days not in CLAIM_DAY_CHOICES:
                messages.error(request, "默认期限只接受 7/14/21/28 天。")
            elif difficulty not in {choice for choice, _label in LibraryItem.Difficulty.choices}:
                messages.error(request, "难度档位不正确。")
            else:
                fixed_deadline = None
                raw_deadline = str(request.POST.get("fixed_deadline") or "").strip()
                if raw_deadline:
                    fixed_deadline = parse_datetime(raw_deadline)
                    if fixed_deadline is None:
                        messages.error(request, "固定截止时间格式不正确。")
                        return redirect("teacher-library")
                    if fixed_deadline.tzinfo is None:
                        fixed_deadline = fixed_deadline.replace(tzinfo=timezone_now().tzinfo)
                try:
                    LibraryItem.objects.create(
                        library_item_id=next_library_item_id(),
                        source_md=md_item,
                        title=title,
                        course_key=course_key,
                        episode_count=_parse_int(request.POST.get("episode_count"), default=0) or 0,
                        estimated_hours=float(str(request.POST.get("estimated_hours") or "0").strip() or 0),
                        difficulty=difficulty,
                        audience_text=str(request.POST.get("audience_text") or "").strip(),
                        defense_note=str(request.POST.get("defense_note") or "").strip(),
                        default_days=default_days,
                        fixed_deadline=fixed_deadline,
                        max_active_claims=_parse_int(request.POST.get("max_active_claims"), default=3) or 3,
                        visibility_school=str(request.POST.get("visibility_school") or "").strip()[:120],
                        visibility_groups=str(request.POST.get("visibility_groups") or "").strip()[:240],
                        sequential_unlock=str(request.POST.get("sequential_unlock") or "").strip().lower() in {"on", "true", "1"},
                        status=LibraryItem.Status.LISTED,
                        published_by=request.user,
                        published_at=timezone_now(),
                    )
                except (IntegrityError, ValueError) as exc:
                    messages.error(request, "上架失败：%s" % exc)
                else:
                    messages.success(request, "《%s》已上架到学习库。" % title)
            return redirect("teacher-library")
    return render(request, TEMPLATE, {
        "page": "manage",
        "items": LibraryItem.objects.select_related("source_md", "published_by").order_by("course_key"),
        "md_items": MarkdownLibraryItem.objects.filter(
            status=MarkdownLibraryItem.Status.APPROVED,
        ).order_by("-created_at"),
        "day_choices": CLAIM_DAY_CHOICES,
    })


@roles_required(Profile.Role.TEACHER, Profile.Role.ADMIN)
def library_claims(request):
    """认领清单：谁领了什么、进度、逾期。"""
    queryset = ClaimRecord.objects.select_related("library_item", "assignment").order_by("-claimed_at")
    status = str(request.GET.get("status") or "").strip()
    if status in {choice for choice, _label in ClaimRecord.Status.choices}:
        queryset = queryset.filter(status=status)
    keyword = str(request.GET.get("q") or "").strip()
    if keyword:
        queryset = queryset.filter(
            Q(student_id__icontains=keyword) | Q(library_item__title__icontains=keyword),
        )
    return render(request, TEMPLATE, {
        "page": "claims",
        "claims": queryset,
        "status_filter": status,
        "keyword": keyword,
    })


@roles_required(Profile.Role.TEACHER, Profile.Role.ADMIN)
def extend_requests(request):
    """二次延期审批队列。"""
    return render(request, TEMPLATE, {
        "page": "extend-requests",
        "pending": _pending_extend_claims(),
    })


@require_POST
@roles_required(Profile.Role.TEACHER, Profile.Role.ADMIN)
def extend_decide(request, claim_id: str):
    """二次延期审批：通过后 deadline 顺延、驳回后原截止不变。"""
    claim = get_object_or_404(ClaimRecord, claim_id=claim_id)
    snapshot = dict(claim.progress_snapshot or {})
    pending = snapshot.get("pending_extend_request")
    if not isinstance(pending, dict):
        messages.error(request, "该认领没有待审批的延期申请。")
        return redirect("teacher-library-extend-requests")
    decision = str(request.POST.get("decision") or "").strip()
    note = str(request.POST.get("teacher_note") or "").strip()[:500]
    days = pending.get("days") or AUTO_EXTEND_DAYS
    try:
        days = int(days)
    except (TypeError, ValueError):
        days = AUTO_EXTEND_DAYS
    history = list(snapshot.get("extend_history") or [])
    if decision == "approved":
        claim.deadline_at = claim.deadline_at + timedelta(days=days)
        claim.extended_times = claim.extended_times + 1
        claim.status = ClaimRecord.Status.EXTENDED
        history.append({
            "decided_at": timezone_now().isoformat(),
            "decision": "approved",
            "days": days,
            "note": note,
        })
        messages.success(request, "已批准 %s 的延期申请，截止顺延 %s 天。" % (claim.student_id, days))
    elif decision == "rejected":
        history.append({
            "decided_at": timezone_now().isoformat(),
            "decision": "rejected",
            "days": days,
            "note": note,
        })
        messages.success(request, "已驳回 %s 的延期申请，原截止不变。" % claim.student_id)
    else:
        messages.error(request, "审批意见不正确。")
        return redirect("teacher-library-extend-requests")
    snapshot.pop("pending_extend_request", None)
    snapshot["extend_history"] = history[-20:]
    claim.progress_snapshot = snapshot
    # 审批通过同步认领建的 Assignment 截止（与 ClaimRecord 同一
    # transaction 内；驳回则原截止不变、Assignment 也不动）。
    # assignment 为空的待确认认领无事可做（沿用退回那路的写法）。
    with transaction.atomic():
        claim.save(update_fields=["deadline_at", "extended_times", "status", "progress_snapshot"])
        if decision == "approved":
            assignment = claim.assignment
            if assignment is not None and assignment.status != Assignment.Status.CLOSED:
                assignment.deadline_at = claim.deadline_at
                assignment.save(update_fields=["deadline_at"])
    return redirect("teacher-library-extend-requests")


# ==== 0.15.0 教师端徽章页 begin ====
# “里程碑（不关联课程）”筛选的哨兵值：里程碑获奖记录的 library_item 恒为空，
# 与按 course_key 筛选的课程徽章互斥，见 library_badges。
MILESTONE_COURSE_FILTER = "__milestone__"


def _badge_rule_text(definition):
    """规则/条件一列：只写 badges.py 里已有的规则，不编新规则。"""
    if definition.kind == BadgeDefinition.Kind.COURSE:
        return "完成一门课程（SC-31 看完算做完口径）"
    return "单份作业满分、每人最多一枚"


def _badge_scope_text(definition):
    """所属课程一列：定义本身不带课程范围，课程徽章通用、里程碑不关联课程。"""
    if definition.kind == BadgeDefinition.Kind.COURSE:
        return "全部课程"
    return "—"


# 颁发记录分页常量：口径照 grading.build_queue（默认 50、夹在 1..100）。
BADGE_RECORDS_DEFAULT_PAGE_SIZE = 50
BADGE_RECORDS_MAX_PAGE_SIZE = 100


def _parse_badge_records_page(request):
    """颁发记录分页参数：照 grading.build_queue 的夹值口径。

    page_size 默认 50、夹在 1..100；page 默认 1、最小 1；非法值回落
    到默认值，不 500。页码不夹上界（与 build_queue 一致）：超出最后
    一页时显示现有空态，不报错。
    """
    try:
        page_size = int(request.GET.get("page_size") or BADGE_RECORDS_DEFAULT_PAGE_SIZE)
    except (TypeError, ValueError):
        page_size = BADGE_RECORDS_DEFAULT_PAGE_SIZE
    page_size = max(1, min(BADGE_RECORDS_MAX_PAGE_SIZE, page_size))
    try:
        page = int(request.GET.get("page") or 1)
    except (TypeError, ValueError):
        page = 1
    page = max(1, page)
    return page, page_size


@roles_required(Profile.Role.TEACHER, Profile.Role.ADMIN)
def library_badges(request):
    """徽章管理：定义列表 + 已颁发记录 + 手动补颁。

    手动补颁直接复用 ``badges.award_badges_for_student``（日常颁发与历史
    补发共用同一函数），不新立颁发规则：COMPLETED 状态的认领直接颁发，
    进行中的认领走同一 SC-31 判定，未完成则一枚不发。
    """
    if request.method == "POST":
        action = str(request.POST.get("action") or "").strip()
        if action == "award":
            student_id = str(request.POST.get("student_id") or "").strip()
            school_name = str(request.POST.get("school_name") or "").strip()
            if not student_id or not school_name:
                messages.error(request, "学生标识与学校必填。")
            else:
                result = award_badges_for_student(
                    student_id=student_id, school_name=school_name, dry_run=False,
                )
                awarded = result["course_awarded"] + result["milestone_awarded"]
                if awarded:
                    messages.success(
                        request,
                        "已颁发 %s 枚课程徽章、%s 枚里程碑徽章。" % (
                            result["course_awarded"], result["milestone_awarded"],
                        ),
                    )
                else:
                    messages.info(request, "没有可颁发的徽章。")
            return redirect("teacher-library-badges")
    # 首次访问即建默认定义（VERIFICATION §5 ①）：ensure_default_definitions
    # 是两行 get_or_create 的幂等写入，已有定义一行不改；只在 GET 渲染
    # 路径调用，POST 的补颁分支在 redirect 之前就已返回。
    ensure_default_definitions()
    definitions = list(
        BadgeDefinition.objects.annotate(awarded_count=Count("awards")).order_by("code")
    )
    for definition in definitions:
        definition.rule_text = _badge_rule_text(definition)
        definition.scope_text = _badge_scope_text(definition)
    course_keys = list(
        StudentBadge.objects.exclude(library_item__isnull=True)
        .values_list("library_item__course_key", flat=True)
        .distinct()
        .order_by("library_item__course_key")
    )
    records = StudentBadge.objects.select_related("badge", "library_item").order_by("-awarded_at", "-id")
    course_filter = str(request.GET.get("course") or "").strip()
    if course_filter == MILESTONE_COURSE_FILTER:
        records = records.filter(library_item__isnull=True)
    elif course_filter:
        records = records.filter(library_item__course_key=course_filter)
    student_filter = str(request.GET.get("student") or "").strip()
    if student_filter:
        records = records.filter(student_id__icontains=student_filter)
    school_filter = str(request.GET.get("school") or "").strip()
    if school_filter:
        records = records.filter(school_name__icontains=school_filter)
    # 颁发记录分页（VERIFICATION §5 ②）：total_pages 公式与 grading
    # .build_queue、progress.py、review_repository.py 完全一致。
    # context 键名带 records_ 前缀：模板的 page 已被页签占用（'badges' /
    # 'calendar'），不能复用 page / page_size / total_pages。
    page, page_size = _parse_badge_records_page(request)
    records_total = records.count()
    total_pages = max(1, (records_total + page_size - 1) // page_size)
    records = records[(page - 1) * page_size:page * page_size]
    return render(request, TEMPLATE, {
        "page": "badges",
        "definitions": definitions,
        "records": records,
        "course_keys": course_keys,
        "course_filter": course_filter,
        "student_filter": student_filter,
        "school_filter": school_filter,
        "milestone_filter": MILESTONE_COURSE_FILTER,
        "records_page": page,
        "records_page_size": page_size,
        "records_total_pages": total_pages,
        "records_total": records_total,
    })
# ==== 0.15.0 教师端徽章页 end ====


def _parse_month(raw, *, today):
    """解析 ?month=YYYY-MM；非法或缺失时回落到今天所在月。"""
    try:
        year_text, month_text = str(raw or "").strip().split("-")
        year, month = int(year_text), int(month_text)
        if not 1 <= month <= 12:
            raise ValueError
        return year, month
    except (TypeError, ValueError):
        return today.year, today.month


def _shift_month(year, month, *, delta):
    """上月/下月（delta=-1/+1），返回 YYYY-MM。"""
    total = (year * 12 + (month - 1)) + delta
    return "%04d-%02d" % (total // 12, total % 12 + 1)


@roles_required(Profile.Role.TEACHER, Profile.Role.ADMIN)
def library_calendar(request):
    """学习日历教师页：服务端渲染 teacher_calendar 接口的同一份数据。

    不改 API、不重写聚合、不另算红标：视图内直接调
    ``calendar_api.teacher_calendar(request)``（同一 request，
    ``?school_name=`` 自然透传），解析 JSON 后传模板。红标只用接口返回的
    ``overdue_count`` / ``soon_count`` / ``is_overdue`` / ``is_soon``；
    文案只用接口返回的 ``days_until``。默认选中今天（有数据时），否则选
    最近一个非全逾期日（与学生侧 renderDeadlineCalendar 的选中逻辑一致）。
    """
    from .views import calendar_api as _calendar_api

    payload = json.loads(_calendar_api.teacher_calendar(request).content.decode("utf-8"))
    today = date.fromisoformat(payload["today"])
    year, month = _parse_month(request.GET.get("month"), today=today)
    month_key = "%04d-%02d" % (year, month)
    school_name = payload.get("school_name") or ""
    days_by_date = {day["date"]: day for day in payload["days"]}
    selected_date = None
    selected_raw = str(request.GET.get("day") or "").strip()
    if selected_raw in days_by_date:
        selected_date = selected_raw
    elif today.isoformat() in days_by_date:
        selected_date = today.isoformat()
    else:
        for day in payload["days"]:
            if not all(entry["is_overdue"] for entry in day["entries"]):
                selected_date = day["date"]
                break
    selected_day = days_by_date.get(selected_date) if selected_date else None
    detail_entries = []
    if selected_day is not None:
        for entry in selected_day["entries"]:
            item = dict(entry)
            item["deadline_at"] = _format_calendar_deadline(entry.get("deadline_at"))
            if entry["is_overdue"]:
                item["flag_text"] = "已逾期 %s 天" % (-entry["days_until"],)
            elif entry["days_until"] == 0:
                item["flag_text"] = "今天截止"
            else:
                item["flag_text"] = "还有 %s 天" % entry["days_until"]
            detail_entries.append(item)

    def _month_url(target_month):
        query = {"month": target_month}
        if school_name:
            query["school_name"] = school_name
        return "?" + urlencode(query)

    first_weekday, day_count = _calendar_mod.monthrange(year, month)
    cells = [{"blank": True} for _ in range(first_weekday)]
    for day_num in range(1, day_count + 1):
        key = "%04d-%02d-%02d" % (year, month, day_num)
        row = days_by_date.get(key)
        query = {"month": month_key, "day": key}
        if school_name:
            query["school_name"] = school_name
        cells.append({
            "blank": False,
            "date": key,
            "day_num": day_num,
            "claim_count": row["claim_count"] if row else 0,
            "assigned_count": row["assigned_count"] if row else 0,
            "overdue_count": row["overdue_count"] if row else 0,
            "soon_count": row["soon_count"] if row else 0,
            "is_today": key == today.isoformat(),
            "is_selected": key == selected_date,
            "url": "?" + urlencode(query),
        })
    return render(request, TEMPLATE, {
        "page": "calendar",
        "month_label": "%s 年 %s 月" % (year, month),
        "month_key": month_key,
        "prev_month_url": _month_url(_shift_month(year, month, delta=-1)),
        "next_month_url": _month_url(_shift_month(year, month, delta=1)),
        "school_filter": school_name,
        "total": payload["total"],
        "cells": cells,
        "selected_date": selected_date,
        "selected_day": selected_day,
        "detail_entries": detail_entries,
    })


# ==== 教师端按作业分模块进度（申领进度，2026-12-13）begin ====
# 只做加法：两条新只读页面，口径与聚合全在 dashboard/library_progress.py。
# 权限同其它教师页：教师/管理员，只读教师在 GET 上等同教师（access.py）。
PROGRESS_TEMPLATE = "dashboard/teacher_library_progress.html"


@roles_required(Profile.Role.TEACHER, Profile.Role.ADMIN)
def library_progress(request):
    """申领进度列表：按学习库条目逐行汇总（申领人数/分桶/完成率/平均/逾期）。"""
    result = build_library_progress()
    direct = build_direct_progress()
    return render(request, PROGRESS_TEMPLATE, {
        "page": "progress",
        "mode": "list",
        "rows": result["rows"],
        "direct_rows": direct["rows"],
        "baseline_missing": result["baseline_missing"] or direct["baseline_missing"],
    })


@roles_required(Profile.Role.TEACHER, Profile.Role.ADMIN)
def library_progress_detail(request, library_item_id: str):
    """申领进度详情：单个条目逐人进度。

    路由参数是条目编码（LIB-…）；传纯数字时退回按主键找，
    方便从后台/旧链接跳进来。两者都找不到才 404。
    """
    item = LibraryItem.objects.select_related("source_md").filter(
        library_item_id=library_item_id,
    ).first()
    if item is None and str(library_item_id).isdigit():
        item = LibraryItem.objects.select_related("source_md").filter(
            pk=int(library_item_id),
        ).first()
    if item is None:
        from django.http import Http404

        raise Http404("学习库条目不存在：%s" % library_item_id)
    result = build_library_item_progress(item)
    return render(request, PROGRESS_TEMPLATE, {
        "page": "progress",
        "mode": "detail",
        "row": result["row"],
        "baseline_missing": result["baseline_missing"],
    })
# ==== 教师端按作业分模块进度（申领进度，2026-12-13）end ====


# ==== 教师端进度页直接下发作业区（2026-12-13，081）begin ====
# 只做加法：列表页新增“直接下发作业”区（申领区原样），这里补逐人详情
# 一条新只读页面；口径与聚合全在 dashboard/direct_assignment_progress.py。
# 权限同其它教师页：教师/管理员，只读教师在 GET 上等同教师（access.py）。


@roles_required(Profile.Role.TEACHER, Profile.Role.ADMIN)
def library_progress_direct_detail(request, assignment_id: str):
    """直接下发作业逐人详情：单份 Assignment 的收件人逐人进度。

    路由参数是作业公开编号（assignment_id）；纯数字时退回按主键找。
    只认直接下发集合（已发布/已关闭且无申领记录指向）：申领建的
    作业、草稿都 404，不在本区重复展示。
    """
    queryset = direct_assignments()
    assignment = queryset.filter(assignment_id=assignment_id).first()
    if assignment is None and str(assignment_id).isdigit():
        assignment = queryset.filter(pk=int(assignment_id)).first()
    if assignment is None:
        from django.http import Http404

        raise Http404("直接下发作业不存在：%s" % assignment_id)
    result = build_direct_assignment_progress(assignment)
    return render(request, PROGRESS_TEMPLATE, {
        "page": "progress",
        "mode": "direct_detail",
        "row": result["row"],
        "baseline_missing": result["baseline_missing"],
    })
# ==== 教师端进度页直接下发作业区（2026-12-13，081）end ===
