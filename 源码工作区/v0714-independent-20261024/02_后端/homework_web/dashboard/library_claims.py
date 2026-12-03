# -*- coding: utf-8 -*-
"""学习库认领服务层（0.14.0 Phase 1 新增）。

只做加法：新文件，不碰 ``md_library.py``、``views/api.py`` 现有函数。

复用点（计划 §2.2）：
- ``build_claim_assignment`` 照抄 ``md_library.publish()``:347-373 的建表顺序
  （create → target_students.set → publish_scope 冻结 →
  ``_ensure_assignment_snapshot``），只改三处：目标学生只放该生一人、
  ``deadline_at`` 显式写（``publish()`` 本体不设截止，认领必须显式写，
  否则期限/逾期/日报分母全部失效）、``instructions`` 改写为认领来源。
- ``count_active_claims`` 是上限 3 门判断的唯一入口。
- ``overdue_sweep`` 按 SC-31 口径翻状态，只改 ``ClaimRecord.status``
  （逾期完成时在 ``progress_snapshot`` 里记 ``completed_late=True`` 以便
  与按时完成区分统计），不删任务、不锁账号、不动 ``Assignment`` 本体。
"""
from __future__ import annotations

from datetime import timedelta

from django.conf import settings
from django.utils import timezone

from accounts.models import Profile
from . import audience
from .models import Assignment, ClaimRecord, LibraryItem, MarkdownLibraryItem
from .on_time_readonly import UNSET, build_insights
from .review_repository import ReviewDataError, _readonly_connection

# 认领期限档（设计 §0/§3.2：7/14/21/28，默认 14）。
CLAIM_DAY_CHOICES = (7, 14, 21, 28)
DEFAULT_CLAIM_DAYS = 14
# 仍在进行中的认领状态：进行中 + 已延期（已获延期仍在进行，同样占上限名额、
# 同样参与逾期扫描；见 ClaimRecord.Status 的说明）。
ACTIVE_CLAIM_STATUSES = (ClaimRecord.Status.ACTIVE, ClaimRecord.Status.EXTENDED)
# 首次延期自动批的天数（设计 §3.2）。
AUTO_EXTEND_DAYS = 7


def next_library_item_id() -> str:
    """生成下一个条目编码 ``LIB-YYYYMMDD-NNN``（当天序号顺延）。"""
    base = "LIB-%s-" % timezone.now().strftime("%Y%m%d")
    return _next_code(LibraryItem, "library_item_id", base, width=3)


def next_claim_id() -> str:
    """生成下一个认领编码 ``CLM-YYYYMMDD-NNNN``（当天序号顺延）。"""
    base = "CLM-%s-" % timezone.now().strftime("%Y%m%d")
    return _next_code(ClaimRecord, "claim_id", base, width=4)


def _next_code(model, field: str, base: str, *, width: int) -> str:
    existing = model.objects.filter(**{field + "__startswith": base}).count()
    for number in range(existing + 1, existing + 100):
        code = "%s%0*d" % (base, width, number)
        if not model.objects.filter(**{field: code}).exists():
            return code
    raise ValueError("当天编码已用完：%s" % base)


def compute_deadline(item: LibraryItem, start_at, days=None):
    """算认领截止：``fixed_deadline`` 优先，否则 ``start_at + 期限档``。

    ``days`` 只接受 7/14/21/28（默认取条目的 ``default_days``）；非法档位
    直接抛 ``ValueError``，调用方转 400。
    """
    if item.fixed_deadline is not None:
        return item.fixed_deadline
    chosen = item.default_days if days is None else days
    try:
        chosen = int(chosen)
    except (TypeError, ValueError):
        raise ValueError("期限档只接受 7/14/21/28 天。")
    if chosen not in CLAIM_DAY_CHOICES:
        raise ValueError("期限档只接受 7/14/21/28 天。")
    return start_at + timedelta(days=chosen)


def build_claim_assignment(
    *,
    item: LibraryItem,
    md_item: MarkdownLibraryItem,
    profile: Profile,
    start_at,
    deadline_at,
    created_by,
    claim_id: str = "",
) -> Assignment:
    """按 ``publish()`` 的建表顺序给认领建一人可见的 Assignment。

    只改三处（计划 §2.2 第 1 条）：``target_students`` 只放该学生一人；
    ``deadline_at`` 显式写（必填，本函数内断言非空）；``instructions``
    改写为认领来源。``opens_at`` 取 ``start_at``（预约开始的在预约期内
    不开放、不计逾期、不进应学分母）。调用方负责包在事务里（认领记录与
    作业同建同回滚）；本函数不自己开事务。
    """
    if deadline_at is None:
        raise ValueError("deadline_at 必填：认领建的 Assignment 必须显式写截止时间。")
    validation = md_item.validation or {}
    cards = validation.get("cards", 0)
    shape = "课程册" if validation.get("format") == "course_archive" else "逐集"
    claim_ref = "；Claim %s" % claim_id if claim_id else ""
    assignment = Assignment.objects.create(
        title=item.title,
        school_name=profile.school_name,
        created_by=created_by,
        status=Assignment.Status.PUBLISHED,
        opens_at=start_at,
        deadline_at=deadline_at,
        source_markdown=md_item.source_markdown,
        source_filename=md_item.source_filename,
        source_sha256=md_item.source_sha256,
        instructions="学习库认领 %s%s；%s 张任务卡（%s形态）。" % (
            item.library_item_id, claim_ref, cards, shape,
        ),
    )
    assignment.target_students.set([profile])
    assignment.publish_scope = audience.scope_snapshot(audience.resolve_for_assignment(assignment))
    assignment.save(update_fields=["publish_scope"])
    from .views import _ensure_assignment_snapshot
    _ensure_assignment_snapshot(
        assignment,
        created_by=created_by,
        change_reason="学习库认领 %s%s" % (item.library_item_id, claim_ref),
    )
    return assignment


def count_active_claims(*, student_id: str, school_name: str) -> int:
    """进行中认领数 + 该生进行中的已下发必做任务数（上限判断的唯一入口）。

    必做任务以 ``Assignment`` 表为准：``status=PUBLISHED``、对该生可见、
    ``_assignment_is_open`` 为真；认领建的作业已在 ``ClaimRecord`` 里计数，
    这里按 ``assignment_id`` 排除，不重复算。
    """
    from .views import (
        _assignment_is_open,
        _assignment_visible_to_student,
        _resolve_student_scope,
    )

    student_id = (student_id or "").strip()
    school_name = (school_name or "").strip()
    claims = ClaimRecord.objects.filter(
        student_id=student_id,
        school_name=school_name,
        status__in=ACTIVE_CLAIM_STATUSES,
    ).count()
    claimed_assignment_ids = set(
        ClaimRecord.objects.filter(
            student_id=student_id, school_name=school_name,
        ).exclude(assignment__isnull=True).values_list("assignment_id", flat=True)
    )
    scope = _resolve_student_scope(student_id, school_name)
    if scope is None:
        return claims
    school, class_name = scope
    profile = Profile.objects.filter(
        role=Profile.Role.STUDENT,
        school_name=school,
        student_name=student_id,
        user__is_active=True,
    ).first()
    mandatory = 0
    for assignment in Assignment.objects.filter(
        status=Assignment.Status.PUBLISHED, school_name=school,
    ):
        if assignment.pk in claimed_assignment_ids:
            continue
        if _assignment_visible_to_student(assignment, school, class_name, profile) and _assignment_is_open(assignment):
            mandatory += 1
    return claims + mandatory


def claim_has_submission(claim: ClaimRecord) -> bool:
    """该认领任务在 ``review_results`` 里有没有提交记录（只读）。

    认领尚未建作业（无 Profile 待确认）时返回 False。评审库不可用时抛
    ``ReviewDataError``，调用方按 503 处理（无法确认是否已提交时不放行
    退回）。
    """
    assignment = claim.assignment
    if assignment is None:
        return False
    with _readonly_connection(settings.REVIEW_DATABASE_PATH) as connection:
        row = connection.execute(
            "SELECT id FROM review_results "
            "WHERE school_name = ? AND student_name = ? AND assignment_key = ? LIMIT 1",
            (claim.school_name, claim.student_id, assignment.assignment_id),
        ).fetchone()
        return row is not None


def _sc31_completed(claim: ClaimRecord) -> bool:
    """默认的 SC-31 完成判定：该认领的全部视频集都按时。

    复用 ``on_time_readonly.build_insights``（与教师端按时率洞察同一口径、
    同一数据源：云档案快照里的观看比 + 评审库回执 + Assignment 截止）。
    ``on_time_rate == 1.0`` 即全部集按时；无云档案、无截止、标题撞车、
    评审库不可用时一律判未完成（扫为已逾期，不静默放过）。
    """
    assignment = claim.assignment
    if assignment is None:
        return False
    try:
        payload = build_insights(claim.school_name, assignment.title, claim.student_id)
    except Exception:
        return False
    if not isinstance(payload, dict) or not payload.get("ok"):
        return False
    students = payload.get("students") or []
    if not students:
        return False
    rate = students[0].get("on_time_rate")
    return isinstance(rate, (int, float)) and rate != UNSET and rate >= 1.0


def overdue_sweep(*, now=None, completion_check=None, dry_run=False) -> dict:
    """到期扫描：``status=进行中/已延期 且 deadline_at < now`` 的记录按 SC-31
    口径翻为已完成（逾期完成）/已逾期。

    只改 ``ClaimRecord.status``（逾期完成时在 ``progress_snapshot`` 里记
    ``completed_late=True`` 以便与按时完成区分统计）；不删任务、不锁账号、
    不动 ``Assignment`` 本体。``completion_check`` 供测试注入判定函数，
    默认走 ``_sc31_completed``；``dry_run`` 只计数不写库。
    """
    now = now or timezone.now()
    check = completion_check or _sc31_completed
    result = {"checked": 0, "completed": 0, "overdue": 0, "errors": []}
    due = ClaimRecord.objects.filter(
        status__in=ACTIVE_CLAIM_STATUSES,
        deadline_at__isnull=False,
        deadline_at__lt=now,
    ).select_related("assignment", "library_item")
    for claim in due:
        result["checked"] += 1
        try:
            done = bool(check(claim))
        except Exception as exc:  # noqa: BLE001 - 单条判定炸了不拦整批扫描
            result["errors"].append({"claim_id": claim.claim_id, "error": str(exc)})
            continue
        if dry_run:
            result["completed" if done else "overdue"] += 1
            continue
        if done:
            snapshot = dict(claim.progress_snapshot or {})
            snapshot["completed_late"] = True
            claim.progress_snapshot = snapshot
            claim.status = ClaimRecord.Status.COMPLETED
            claim.save(update_fields=["status", "progress_snapshot"])
            result["completed"] += 1
        else:
            claim.status = ClaimRecord.Status.OVERDUE
            claim.save(update_fields=["status"])
            result["overdue"] += 1
    return result


def student_claim_summary(*, student_id: str, school_name: str) -> dict:
    """给日报/推送复用的聚合（只读）：各状态计数 + 每条的作业名与截止。"""
    student_id = (student_id or "").strip()
    school_name = (school_name or "").strip()
    claims = (
        ClaimRecord.objects.filter(student_id=student_id, school_name=school_name)
        .select_related("library_item", "assignment")
        .order_by("-claimed_at")
    )
    counts = {status: 0 for status, _label in ClaimRecord.Status.choices}
    items = []
    for claim in claims:
        counts[claim.status] = counts.get(claim.status, 0) + 1
        items.append({
            "claim_id": claim.claim_id,
            "library_item_id": claim.library_item.library_item_id,
            "title": claim.library_item.title,
            "status": claim.status,
            "status_label": claim.get_status_display(),
            "assignment_id": claim.assignment.assignment_id if claim.assignment else None,
            "start_at": claim.start_at.isoformat() if claim.start_at else None,
            "deadline_at": claim.deadline_at.isoformat() if claim.deadline_at else None,
            "claimed_at": claim.claimed_at.isoformat() if claim.claimed_at else None,
        })
    return {
        "student_id": student_id,
        "school_name": school_name,
        "counts": counts,
        "total": len(items),
        "claims": items,
    }
