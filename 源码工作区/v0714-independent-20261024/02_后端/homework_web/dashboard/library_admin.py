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

from datetime import timedelta

from django.contrib import messages
from django.db import IntegrityError, transaction
from django.db.models import Q
from django.shortcuts import get_object_or_404, redirect, render
from django.utils.dateparse import parse_datetime
from django.views.decorators.http import require_POST

from accounts.models import Profile
from .access import roles_required
from .library_claims import AUTO_EXTEND_DAYS, CLAIM_DAY_CHOICES, next_library_item_id
from .models import Assignment, ClaimRecord, LibraryItem, MarkdownLibraryItem
from .views.common import timezone_now

TEMPLATE = "dashboard/teacher_library.html"


def _parse_int(raw, *, default=None):
    try:
        return int(str(raw or "").strip())
    except (TypeError, ValueError):
        return default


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
