# -*- coding: utf-8 -*-
"""学习库学生接口（0.14.0 Phase 1 新增）：7 个新接口，只新增。

- 读接口（列表/详情/我的认领/单条认领详情）：沿用现有学生口径
  （``student_id`` + ``school_name`` 查询参数，无令牌），与
  ``GET /api/assignments/`` 同款。
- 写接口（认领/退回/延期）：复用 SC-35 的 DeviceToken 鉴权
  （``Authorization: Bearer <DeviceToken 原文>``，
  ``learning_dashboard_views._authenticate_token`` 同款），三个写接口
  用同一套；无令牌/令牌无效 → 401，令牌非学生 → 403，身份不一致 → 403。
- 无 Profile 学生：令牌账号的 Profile 行为空身份（学校/姓名未登记；
  accounts 的 post_save 信号会给每个新账号自动建空 Profile 行，所以
  生产里“查无 Profile”就是这种形态）时，认领只建 ``ClaimRecord``、
  ``assignment_id`` 留空，返回“待教师确认身份”；绝不擅自补建 Profile
  （计划 §2.5 待定项 B 方案 i）。
- 详情接口只返回学生版内容：MD 正文走 ``views/common._student_markdown``
  过滤，教师版答案绝不下发；响应里不带 ``source_sha256``。
"""
from __future__ import annotations

import re
from datetime import timedelta

from django.db import IntegrityError, transaction
from django.db.models import Q
from django.utils.dateparse import parse_datetime
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_GET, require_POST

from accounts.models import Profile
from ..learning_dashboard_views import _authenticate_token
from ..library_claims import (
    ACTIVE_CLAIM_STATUSES,
    AUTO_EXTEND_DAYS,
    CLAIM_DAY_CHOICES,
    build_claim_assignment,
    claim_has_submission,
    compute_deadline,
    count_active_claims,
    next_claim_id,
)
from ..library_unlocks import compute_unlocks
from ..models import Assignment, ClaimRecord, LibraryItem
from ..review_repository import ReviewDataError
from .api import (
    _api_error,
    _api_json,
    _resolve_student_scope,
)
from .common import _json_body, _student_markdown, timezone_now

# 同时可领上限（进行中，含已下发的必做任务；设计 §0 第 2 条）。
MAX_ACTIVE_CLAIMS = 3
# 退回冷静期：领后 24 小时内无条件退回（设计 §3.2）。
WITHDRAW_FREE_HOURS = 24
# 开始时间可预约未来 7 天内（设计 §3.2）。
START_WINDOW_DAYS = 7
# 分页：页大小默认 20，上限 100（与现有列表接口一致）。
DEFAULT_PAGE_SIZE = 20
MAX_PAGE_SIZE = 100


# ---------------------------------------------------------------------------
# 身份
# ---------------------------------------------------------------------------

def _token_identity(request):
    """写接口的 DeviceToken 身份。

    返回 ``(user, profile, student_id, school_name, error_response)``；
    ``error_response`` 非空时调用方直接返回它。``profile`` 为 None 表示
    令牌账号尚未建立学生档案（走“待教师确认身份”分支）。
    """
    token, error = _authenticate_token(request)
    if token is None:
        message = "缺少设备令牌。" if error == "missing_token" else "设备令牌无效或已撤销。"
        return None, None, "", "", _api_error(error, message, 401)
    user = token.user
    profile = getattr(user, "profile", None)
    if profile is not None and profile.role != Profile.Role.STUDENT:
        return None, None, "", "", _api_error("not_a_student", "该令牌不是学生账号。", 403)
    if profile is not None:
        school_name = (profile.school_name or "").strip()
        student_id = (profile.student_name or "").strip()
        if school_name and student_id:
            body = _json_body(request)
            wanted_student = str(body.get("student_id") or request.GET.get("student_id") or "").strip()
            wanted_school = str(body.get("school_name") or request.GET.get("school_name") or "").strip()
            if (wanted_student and wanted_student != student_id) or (
                wanted_school and wanted_school != school_name
            ):
                return None, None, "", "", _api_error("forbidden", "只能操作自己的认领记录。", 403)
            return user, profile, student_id, school_name, None
        # Profile 行存在但学校/姓名为空（账号已建、身份未登记）：按“无 Profile
        # 学生”走待确认分支，不擅自补建 Profile（计划 §2.5 待定项 B 方案 i）。
        # accounts 的 post_save 信号会给每个新账号自动建一个空 Profile 行，
        # 所以“查无 Profile”在生产里就是这种形态，不是“行不存在”。
    body = _json_body(request)
    student_id = str(body.get("student_id") or request.GET.get("student_id") or "").strip()
    school_name = str(body.get("school_name") or request.GET.get("school_name") or "").strip()
    if not student_id:
        return None, None, "", "", _api_error(
            "missing_student_id", "缺少 student_id 参数（该账号尚未建立学生档案，请先联系教师确认身份）。", 400)
    if not school_name:
        return None, None, "", "", _api_error(
            "missing_school_name", "缺少 school_name 参数（该账号尚未建立学生档案，请先联系教师确认身份）。", 400)
    return user, None, student_id, school_name, None


def _read_scope(request):
    """读接口的学生口径：``student_id`` + ``school_name``。

    返回 ``((student_id, school_name, class_name), error_response)``；
    查无此人时学校/班级为空串，调用方按空结果返回（与
    ``api_assignment_list`` 的口径一致）。
    """
    student_id = str(request.GET.get("student_id") or "").strip()
    school_name = str(request.GET.get("school_name") or "").strip()
    if not student_id:
        return None, _api_error("missing_student_id", "缺少 student_id 参数。", 400)
    scope = _resolve_student_scope(student_id, school_name)
    if scope is None:
        return (student_id, "", ""), None
    return (student_id, scope[0], scope[1]), None


def _read_profile(student_id: str, school_name: str):
    return Profile.objects.filter(
        role=Profile.Role.STUDENT,
        school_name=school_name,
        student_name=student_id,
        user__is_active=True,
    ).first()


# ---------------------------------------------------------------------------
# 序列化与可见性
# ---------------------------------------------------------------------------

def _claim_dict(claim: ClaimRecord) -> dict:
    item = claim.library_item
    snapshot = claim.progress_snapshot or {}
    return {
        "claim_id": claim.claim_id,
        "library_item_id": item.library_item_id,
        "title": item.title,
        "course_key": item.course_key,
        "episode_count": item.episode_count,
        "status": claim.status,
        "status_label": claim.get_status_display(),
        "student_id": claim.student_id,
        "school_name": claim.school_name,
        "assignment_id": claim.assignment.assignment_id if claim.assignment else None,
        "start_at": claim.start_at.isoformat() if claim.start_at else None,
        "deadline_at": claim.deadline_at.isoformat() if claim.deadline_at else None,
        "claimed_at": claim.claimed_at.isoformat() if claim.claimed_at else None,
        "defense_partner": claim.defense_partner or "",
        "extended_times": claim.extended_times,
        "withdrawn_at": claim.withdrawn_at.isoformat() if claim.withdrawn_at else None,
        "withdraw_reason": claim.withdraw_reason or "",
        "extend_request": snapshot.get("pending_extend_request"),
    }


def _item_dict(item: LibraryItem, *, my_claim=None) -> dict:
    return {
        "library_item_id": item.library_item_id,
        "title": item.title,
        "course_key": item.course_key,
        "episode_count": item.episode_count,
        "estimated_hours": item.estimated_hours,
        "difficulty": item.difficulty,
        "audience_text": item.audience_text,
        "defense_note": item.defense_note or "",
        "default_days": item.default_days,
        "fixed_deadline": item.fixed_deadline.isoformat() if item.fixed_deadline else None,
        "max_active_claims": item.max_active_claims,
        "visibility_school": item.visibility_school or "",
        "status": item.status,
        "my_claim": my_claim,
    }


def _item_visible_to_student(item: LibraryItem, *, school_name: str, profile=None) -> bool:
    """条目可见范围：学校 + 分组（复用 audience 的学校/分组语义）。

    ``visibility_school`` 为空表示不限学校；``visibility_groups`` 为空表示
    不限分组，否则学生须属于其中至少一个分组。无 Profile 的学生看不到
    限分组的条目（无法核对分组归属时默认不放行）。
    """
    visible_school = (item.visibility_school or "").strip()
    if visible_school and visible_school != (school_name or "").strip():
        return False
    groups = [part.strip() for part in re.split(r"[,，、;；]+", item.visibility_groups or "") if part.strip()]
    if not groups:
        return True
    if profile is None:
        return False
    member_names = set(
        profile.student_groups.filter(is_active=True).values_list("name", flat=True)
    )
    return bool(set(groups) & member_names)


def _active_claim_map(student_id: str, school_name: str) -> dict:
    """该生进行中认领：``library_item_id -> {claim_id, status}``。"""
    result = {}
    for claim in ClaimRecord.objects.filter(
        student_id=student_id, school_name=school_name, status__in=ACTIVE_CLAIM_STATUSES,
    ).select_related("library_item"):
        result[claim.library_item.library_item_id] = {
            "claim_id": claim.claim_id,
            "status": claim.status,
        }
    return result


def _parse_page(request):
    try:
        page = int(request.GET.get("page") or 1)
    except (TypeError, ValueError):
        page = 1
    try:
        page_size = int(request.GET.get("page_size") or DEFAULT_PAGE_SIZE)
    except (TypeError, ValueError):
        page_size = DEFAULT_PAGE_SIZE
    page = max(1, page)
    page_size = min(MAX_PAGE_SIZE, max(1, page_size))
    return page, page_size


# ---------------------------------------------------------------------------
# 1. GET /api/library/ — 学习库列表
# ---------------------------------------------------------------------------

@require_GET
def library_list(request):
    scope, error = _read_scope(request)
    if error is not None:
        return error
    student_id, school_name, _class_name = scope
    profile = _read_profile(student_id, school_name) if school_name else None
    queryset = LibraryItem.objects.filter(status=LibraryItem.Status.LISTED).select_related("source_md")
    difficulty = str(request.GET.get("difficulty") or "").strip()
    if difficulty in {choice for choice, _label in LibraryItem.Difficulty.choices}:
        queryset = queryset.filter(difficulty=difficulty)
    keyword = str(request.GET.get("q") or "").strip()
    if keyword:
        queryset = queryset.filter(
            Q(title__icontains=keyword)
            | Q(course_key__icontains=keyword)
            | Q(audience_text__icontains=keyword)
        )
    for param, lookup in (("min_episodes", "episode_count__gte"), ("max_episodes", "episode_count__lte")):
        raw = str(request.GET.get(param) or "").strip()
        if raw.isdigit():
            queryset = queryset.filter(**{lookup: int(raw)})
    items = [
        item for item in queryset.order_by("title")
        if _item_visible_to_student(item, school_name=school_name, profile=profile)
    ]
    total = len(items)
    page, page_size = _parse_page(request)
    start = (page - 1) * page_size
    claims = _active_claim_map(student_id, school_name)
    return _api_json({
        "student_id": student_id,
        "page": page,
        "page_size": page_size,
        "total": total,
        "items": [
            _item_dict(item, my_claim=claims.get(item.library_item_id))
            for item in items[start:start + page_size]
        ],
    })


# ---------------------------------------------------------------------------
# 2. GET /api/library/<library_item_id>/ — 条目详情（只返回学生版内容）
# ---------------------------------------------------------------------------

@require_GET
def library_detail(request, library_item_id: str):
    scope, error = _read_scope(request)
    if error is not None:
        return error
    student_id, school_name, _class_name = scope
    profile = _read_profile(student_id, school_name) if school_name else None
    item = LibraryItem.objects.filter(library_item_id=library_item_id).select_related("source_md").first()
    if item is None or item.status != LibraryItem.Status.LISTED:
        return _api_error("library_item_not_found", "该条目不存在或已下架。", 404)
    if not _item_visible_to_student(item, school_name=school_name, profile=profile):
        return _api_error("library_item_not_found", "该条目不存在或已下架。", 404)
    md_item = item.source_md
    validation = md_item.validation or {}
    claims = _active_claim_map(student_id, school_name)
    data = _item_dict(item, my_claim=claims.get(item.library_item_id))
    data.update({
        # 只返回学生版正文（_student_markdown 剥掉教师答案章节与行内答案）；
        # 教师版答案绝不下发，响应里也不带 source_sha256。
        "source_markdown": _student_markdown(md_item.source_markdown),
        "source_filename": md_item.source_filename,
        "format": validation.get("format") or "",
        "cards": validation.get("cards", 0),
        "days_choices": list(CLAIM_DAY_CHOICES),
    })
    return _api_json(data)


# ---------------------------------------------------------------------------
# 3. POST /api/library/<library_item_id>/claim — 认领
# ---------------------------------------------------------------------------

@csrf_exempt
@require_POST
def library_claim(request, library_item_id: str):
    user, profile, student_id, school_name, error = _token_identity(request)
    if error is not None:
        return error
    item = LibraryItem.objects.filter(library_item_id=library_item_id).select_related("source_md").first()
    # 校验顺序（计划 §2.5）：条目已上架 → 未重复认领 → 进行中总数 < 3 →
    # 开始时间/期限档合法。
    if item is None or item.status != LibraryItem.Status.LISTED:
        return _api_error("library_item_not_available", "该条目不存在或已下架，无法认领。", 404)
    if not _item_visible_to_student(item, school_name=school_name, profile=profile):
        return _api_error("library_item_not_available", "该条目不在你的可见范围，无法认领。", 404)
    existing = ClaimRecord.objects.filter(
        student_id=student_id,
        school_name=school_name,
        library_item=item,
        status__in=ACTIVE_CLAIM_STATUSES,
    ).first()
    if existing is not None:
        # 幂等：同一学生同一包进行中重复调返回已有记录，不建第二条。
        data = _claim_dict(existing)
        data.update({"already_claimed": True, "pending_identity": existing.assignment is None})
        return _api_json(data)
    if count_active_claims(student_id=student_id, school_name=school_name) >= MAX_ACTIVE_CLAIMS:
        return _api_error(
            "claim_limit_reached",
            "同时进行中的任务已达 3 门（含已下发的必做任务），请先完成或退回一门再领。",
            409,
        )
    body = _json_body(request)
    try:
        days = int(body.get("days", item.default_days))
    except (TypeError, ValueError):
        return _api_error("invalid_days", "期限档只接受 7/14/21/28 天。", 400)
    if days not in CLAIM_DAY_CHOICES:
        return _api_error("invalid_days", "期限档只接受 7/14/21/28 天。", 400)
    now = timezone_now()
    start_at = now
    raw_start = str(body.get("start_at") or "").strip()
    if raw_start:
        parsed = parse_datetime(raw_start)
        if parsed is None:
            return _api_error("invalid_start_at", "开始时间格式不正确。", 400)
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=now.tzinfo)
        start_at = parsed
    if start_at < now - timedelta(minutes=5):
        return _api_error("invalid_start_at", "开始时间不能早于现在。", 400)
    if start_at > now + timedelta(days=START_WINDOW_DAYS):
        return _api_error("invalid_start_at", "开始时间只能预约未来 7 天内。", 400)
    try:
        deadline_at = compute_deadline(item, start_at, days)
    except ValueError as exc:
        return _api_error("invalid_days", str(exc), 400)
    if deadline_at <= start_at:
        return _api_error("invalid_deadline", "该条目的固定截止已过或早于开始时间，无法认领。", 400)
    defense_partner = str(body.get("defense_partner") or "").strip()[:80]
    try:
        with transaction.atomic():
            claim = ClaimRecord.objects.create(
                claim_id=next_claim_id(),
                student_id=student_id,
                school_name=school_name,
                library_item=item,
                status=ClaimRecord.Status.ACTIVE,
                start_at=start_at,
                deadline_at=deadline_at,
                defense_partner=defense_partner,
            )
            if profile is not None:
                assignment = build_claim_assignment(
                    item=item,
                    md_item=item.source_md,
                    profile=profile,
                    start_at=start_at,
                    deadline_at=deadline_at,
                    created_by=user,
                    claim_id=claim.claim_id,
                )
                claim.assignment = assignment
                claim.save(update_fields=["assignment"])
    except IntegrityError:
        # 并发重复认领撞上唯一约束：读回已有记录，按幂等返回。
        existing = ClaimRecord.objects.filter(
            student_id=student_id,
            school_name=school_name,
            library_item=item,
            status__in=ACTIVE_CLAIM_STATUSES,
        ).first()
        if existing is not None:
            data = _claim_dict(existing)
            data.update({"already_claimed": True, "pending_identity": existing.assignment is None})
            return _api_json(data)
        raise
    data = _claim_dict(claim)
    data.update({
        "already_claimed": False,
        "pending_identity": profile is None,
        "message": "认领成功，待教师确认身份后再开始做作业。" if profile is None else "",
    })
    return _api_json(data, status=201)


# ---------------------------------------------------------------------------
# 4. GET /api/library/my-claims/ — 我的认领
# ---------------------------------------------------------------------------

@require_GET
def my_claims(request):
    scope, error = _read_scope(request)
    if error is not None:
        return error
    student_id, school_name, _class_name = scope
    queryset = ClaimRecord.objects.filter(
        student_id=student_id, school_name=school_name,
    ).select_related("library_item", "assignment").order_by("-claimed_at")
    status = str(request.GET.get("status") or "").strip()
    if status in {choice for choice, _label in ClaimRecord.Status.choices}:
        queryset = queryset.filter(status=status)
    return _api_json({
        "student_id": student_id,
        "claims": [_claim_dict(claim) for claim in queryset],
    })


# ---------------------------------------------------------------------------
# 5. POST /api/library/claims/<claim_id>/withdraw — 退回
# ---------------------------------------------------------------------------

@csrf_exempt
@require_POST
def claim_withdraw(request, claim_id: str):
    _user, _profile, student_id, school_name, error = _token_identity(request)
    if error is not None:
        return error
    claim = ClaimRecord.objects.filter(claim_id=claim_id).select_related("library_item", "assignment").first()
    if claim is None or claim.student_id != student_id or claim.school_name != school_name:
        return _api_error("claim_not_found", "认领记录不存在。", 404)
    if claim.status not in ACTIVE_CLAIM_STATUSES:
        return _api_error("invalid_status", "仅进行中的认领可以退回。", 409)
    try:
        submitted = claim_has_submission(claim)
    except ReviewDataError:
        return _api_error("review_store_unavailable", "评审数据暂时不可用，无法确认是否已提交，请稍后再试。", 503)
    if submitted:
        return _api_error("has_submission", "已提交过作业，不能退回，请联系教师处理。", 409)
    body = _json_body(request)
    reason = str(body.get("reason") or "").strip()[:500]
    now = timezone_now()
    if now - claim.claimed_at <= timedelta(hours=WITHDRAW_FREE_HOURS):
        claim.status = ClaimRecord.Status.WITHDRAWN
        claim.withdraw_reason = "24小时内退回" + ("：%s" % reason if reason else "")
    else:
        # 超 24 小时退回记一次“中途退出”（状态：已放弃），进日报退出统计。
        claim.status = ClaimRecord.Status.ABANDONED
        claim.withdraw_reason = "中途退出" + ("：%s" % reason if reason else "")
    claim.withdrawn_at = now
    # 0.14.0 退回关作业（只改状态、不删除）：认领建的 Assignment 与该认领
    # 一一对应，退回后学生不应再在任务列表里看到它。api_assignment_list
    # 只返回 status=PUBLISHED 的行，翻为 CLOSED 即不可见；ClaimRecord
    # 仍保留，进度/日报仍可查。无作业的待确认认领（assignment 为空）无事可做。
    with transaction.atomic():
        claim.save(update_fields=["status", "withdrawn_at", "withdraw_reason"])
        assignment = claim.assignment
        if assignment is not None and assignment.status != Assignment.Status.CLOSED:
            assignment.status = Assignment.Status.CLOSED
            assignment.save(update_fields=["status"])
    return _api_json(_claim_dict(claim))


# ---------------------------------------------------------------------------
# 6. POST /api/library/claims/<claim_id>/extend — 延期
# ---------------------------------------------------------------------------

@csrf_exempt
@require_POST
def claim_extend(request, claim_id: str):
    _user, _profile, student_id, school_name, error = _token_identity(request)
    if error is not None:
        return error
    claim = ClaimRecord.objects.filter(claim_id=claim_id).select_related("library_item", "assignment").first()
    if claim is None or claim.student_id != student_id or claim.school_name != school_name:
        return _api_error("claim_not_found", "认领记录不存在。", 404)
    if claim.status not in ACTIVE_CLAIM_STATUSES:
        return _api_error("invalid_status", "仅进行中的认领可以延期。", 409)
    body = _json_body(request)
    reason = str(body.get("reason") or "").strip()[:500]
    now = timezone_now()
    if claim.extended_times == 0:
        # 首次延期自动批 7 天。认领建的 Assignment 截止同步顺延（与
        # ClaimRecord 同一 transaction 内；学生任务列表按
        # Assignment.deadline_at 判开放，不同步则原截止一过任务就消失）。
        # assignment 为空的待确认认领无事可做（沿用退回那路的写法）。
        new_deadline = claim.deadline_at + timedelta(days=AUTO_EXTEND_DAYS)
        with transaction.atomic():
            claim.deadline_at = new_deadline
            claim.extended_times = 1
            claim.status = ClaimRecord.Status.EXTENDED
            claim.save(update_fields=["deadline_at", "extended_times", "status"])
            assignment = claim.assignment
            if assignment is not None and assignment.status != Assignment.Status.CLOSED:
                assignment.deadline_at = new_deadline
                assignment.save(update_fields=["deadline_at"])
        data = _claim_dict(claim)
        data.update({"extended": True, "message": "首次延期已自动批准 7 天。"})
        return _api_json(data)
    snapshot = dict(claim.progress_snapshot or {})
    pending = snapshot.get("pending_extend_request")
    if isinstance(pending, dict):
        # 已有二次延期申请在审批中，重复调不建第二条。
        data = _claim_dict(claim)
        data.update({"extended": False, "message": "已有延期申请在审批中，请等待教师处理。"})
        return _api_json(data, status=202)
    snapshot["pending_extend_request"] = {
        "requested_at": now.isoformat(),
        "reason": reason,
        "days": AUTO_EXTEND_DAYS,
    }
    claim.progress_snapshot = snapshot
    claim.save(update_fields=["progress_snapshot"])
    data = _claim_dict(claim)
    data.update({"extended": False, "message": "二次延期已提交教师审批，截止时间暂不改动。"})
    return _api_json(data, status=202)


# ---------------------------------------------------------------------------
# 7. GET /api/library/claims/<claim_id>/ — 单条认领详情
# ---------------------------------------------------------------------------

@require_GET
def claim_detail(request, claim_id: str):
    scope, error = _read_scope(request)
    if error is not None:
        return error
    student_id, school_name, _class_name = scope
    claim = ClaimRecord.objects.filter(claim_id=claim_id).select_related("library_item", "assignment").first()
    if claim is None or claim.student_id != student_id or claim.school_name != school_name:
        return _api_error("claim_not_found", "认领记录不存在。", 404)
    return _api_json(_claim_dict(claim))

# ---------------------------------------------------------------------------
# 8. GET /api/library/<library_item_id>/unlocks/ — 每集锁定/解锁态（只读）
# ---------------------------------------------------------------------------

@require_GET
def library_unlocks(request, library_item_id: str):
    """闯关解锁态：只读，不写任何进度。

    与列表/详情同款学生口径（``student_id`` + ``school_name``，无令牌）。
    开关关闭或进度不可读时全部解锁（后者同时报 ``progress_available=False``，
    界面据此提示“进度暂不可用”，不把学生锁在课程外）。
    """
    scope, error = _read_scope(request)
    if error is not None:
        return error
    student_id, school_name, _class_name = scope
    profile = _read_profile(student_id, school_name) if school_name else None
    item = LibraryItem.objects.filter(library_item_id=library_item_id).select_related("source_md").first()
    if item is None or item.status != LibraryItem.Status.LISTED:
        return _api_error("library_item_not_found", "该条目不存在或已下架。", 404)
    if not _item_visible_to_student(item, school_name=school_name, profile=profile):
        return _api_error("library_item_not_found", "该条目不存在或已下架。", 404)
    return _api_json(compute_unlocks(item=item, student_id=student_id, school_name=school_name))
