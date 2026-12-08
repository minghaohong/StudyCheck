# -*- coding: utf-8 -*-
"""错误日志反馈（2026-12-06）：教师/管理员侧的错误日志可见性 + 错误转工单。

背景：0.13.0 已落上报与存储（POST /api/telemetry/events/、日志包、反馈工单），
但管理侧只能单条查（teacher/api/telemetry-visibility，需先知道标识）或走
Django admin 点看，没有“最近出了哪些错、哪个错最热、这个错对应哪张工单”
的列表能力；工单 REPLIED 状态也没有回复内容可给学生看。本文件只补这一环，
不上报、不改上报语义、不动 dashboard/urls.py（与课表分析轮并行，互不碰文件）。

路由挂在 telemetry/urls.py（已 include 进项目 urls，无需改 homework_web/urls.py）。
鉴权沿用 dashboard.access.roles_required("teacher", "admin")，与
telemetry_visibility 同口径；未登录 302（login_required），学生 403。
"""

from __future__ import annotations

import json
from datetime import timedelta

from django.http import JsonResponse
from django.utils import timezone
from django.views.decorators.http import require_GET, require_POST

from dashboard.access import roles_required

from .models import (
    FEEDBACK_CATEGORIES,
    ClientEvent,
    EventFingerprint,
    FeedbackStatus,
    FeedbackStatusLog,
    FeedbackTicket,
)

# 错误三类（上报端点另有 SC-14 学习事件；列表默认不含学习事件，见 DESIGN）。
ERROR_EVENT_TYPES = ("log", "crash", "video_error")

# 安全 payload 白名单：与 dashboard/telemetry_visibility._safe_payload 同一份。
# 崩溃栈全文不回传（含学生本机路径，可能暴露 Windows 用户名），完整栈仍可走
# Django admin 或日志包下载（管理员）看。
_SAFE_PAYLOAD_KEYS = ("course", "bvid", "p", "failure_reason", "reason_code", "exception")

DEFAULT_LIMIT = 50
MAX_LIMIT = 100
DEFAULT_FINGERPRINT_DAYS = 7
MAX_FINGERPRINT_DAYS = 90


def _safe_payload(payload: dict) -> dict:
    return {key: payload.get(key) for key in _SAFE_PAYLOAD_KEYS if key in (payload or {})}


def _event_dict(event: ClientEvent) -> dict:
    return {
        "id": event.id,
        "event_type": event.event_type,
        "student_id": event.student_id,
        "machine_id": event.machine_id,
        "assignment_id": event.assignment_id,
        "app_version": event.app_version,
        "correlation_id": event.correlation_id,
        "dedup_key": event.dedup_key,
        "fingerprint": event.fingerprint,
        "client_event_at": event.client_event_at.isoformat() if event.client_event_at else None,
        "created_at": event.created_at.isoformat(),
        "payload": _safe_payload(event.payload or {}),
    }


def _ticket_dict(ticket: FeedbackTicket) -> dict:
    return {
        "id": ticket.id,
        "category": ticket.category,
        "status": ticket.status,
        "reply": ticket.reply,
        "correlation_id": ticket.correlation_id,
        "created_at": ticket.created_at.isoformat(),
    }


def _parse_int_param(raw: str | None, default: int, minimum: int, maximum: int) -> int:
    try:
        value = int(raw) if raw is not None else default
    except (TypeError, ValueError):
        return default
    return max(minimum, min(maximum, value))


def _parse_datetime_param(raw: str | None):
    """解析 ISO-8601；非法返回 None（调用方据此报 400）。"""
    if not raw:
        return None
    try:
        parsed = timezone.datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except ValueError:
        return None
    if timezone.is_naive(parsed):
        parsed = timezone.make_aware(parsed)
    return parsed


def _apply_event_filters(request, qs):
    """列表通用过滤；返回 (qs, error_code)，error_code 非空即报 400。"""
    event_type = (request.GET.get("event_type") or "").strip()
    if event_type == "all":
        pass
    elif event_type:
        if event_type not in {choice.value for choice in ClientEvent.EventType}:
            return None, "invalid_event_type"
        qs = qs.filter(event_type=event_type)
    else:
        qs = qs.filter(event_type__in=ERROR_EVENT_TYPES)
    for param, field in (
        ("fingerprint", "fingerprint"),
        ("machine_id", "machine_id"),
        ("student_id", "student_id"),
        ("assignment_id", "assignment_id"),
        ("app_version", "app_version"),
    ):
        value = (request.GET.get(param) or "").strip()
        if value:
            qs = qs.filter(**{field: value[:128]})
    since_raw = (request.GET.get("since") or "").strip()
    if since_raw:
        since = _parse_datetime_param(since_raw)
        if since is None:
            return None, "invalid_since"
        qs = qs.filter(created_at__gte=since)
    until_raw = (request.GET.get("until") or "").strip()
    if until_raw:
        until = _parse_datetime_param(until_raw)
        if until is None:
            return None, "invalid_until"
        qs = qs.filter(created_at__lte=until)
    return qs, ""


@require_GET
@roles_required("teacher", "admin")
def error_list(request):
    """GET /api/telemetry/errors/ —— 错误日志列表（倒序、分页）。"""
    qs, error = _apply_event_filters(request, ClientEvent.objects.all().order_by("-created_at"))
    if error:
        return JsonResponse({"error": error}, status=400)
    total = qs.count()
    limit = _parse_int_param(request.GET.get("limit"), DEFAULT_LIMIT, 1, MAX_LIMIT)
    offset = _parse_int_param(request.GET.get("offset"), 0, 0, 1_000_000)
    items = [_event_dict(event) for event in qs[offset : offset + limit]]
    return JsonResponse({"items": items, "total": total, "limit": limit, "offset": offset})


@require_GET
@roles_required("teacher", "admin")
def error_detail(request, event_id: int):
    """GET /api/telemetry/errors/<id>/ —— 单条详情 + 指纹聚合 + 关联工单。"""
    try:
        event = ClientEvent.objects.get(id=event_id)
    except ClientEvent.DoesNotExist:
        return JsonResponse({"error": "not_found"}, status=404)
    aggregate = EventFingerprint.objects.filter(fingerprint=event.fingerprint).first()
    tickets = []
    if event.correlation_id:
        tickets = [
            _ticket_dict(ticket)
            for ticket in FeedbackTicket.objects.filter(
                correlation_id=event.correlation_id
            ).order_by("-created_at")
        ]
    return JsonResponse(
        {
            "event": _event_dict(event),
            "aggregate": {
                "fingerprint": aggregate.fingerprint if aggregate else event.fingerprint,
                "count": aggregate.count if aggregate else 0,
                "first_seen": aggregate.first_seen.isoformat() if aggregate else None,
                "last_seen": aggregate.last_seen.isoformat() if aggregate else None,
            },
            "tickets": tickets,
        }
    )


@require_GET
@roles_required("teacher", "admin")
def fingerprint_ranking(request):
    """GET /api/telemetry/fingerprints/ —— 指纹热榜（按 count 倒序）。"""
    qs = EventFingerprint.objects.all()
    event_type = (request.GET.get("event_type") or "").strip()
    if event_type:
        if event_type not in {choice.value for choice in ClientEvent.EventType}:
            return JsonResponse({"error": "invalid_event_type"}, status=400)
        qs = qs.filter(event_type=event_type)
    days = _parse_int_param(
        request.GET.get("days"), DEFAULT_FINGERPRINT_DAYS, 1, MAX_FINGERPRINT_DAYS
    )
    qs = qs.filter(last_seen__gte=timezone.now() - timedelta(days=days))
    qs = qs.order_by("-count", "-last_seen")
    total = qs.count()
    limit = _parse_int_param(request.GET.get("limit"), 20, 1, MAX_LIMIT)
    items = [
        {
            "fingerprint": row.fingerprint,
            "event_type": row.event_type,
            "count": row.count,
            "first_seen": row.first_seen.isoformat(),
            "last_seen": row.last_seen.isoformat(),
            "sample": _safe_payload(row.sample_payload or {}),
        }
        for row in qs[:limit]
    ]
    return JsonResponse({"items": items, "total": total, "limit": limit, "days": days})


def _auto_summary(event: ClientEvent) -> str:
    """转工单时 content 为空的默认摘要（不超过 500 字）。"""
    safe = _safe_payload(event.payload or {})
    reason = safe.get("failure_reason") or safe.get("reason_code") or safe.get("exception") or ""
    head = f"[{event.event_type}] 指纹 {event.fingerprint[:12]}"
    if event.app_version:
        head += f"（客户端 {event.app_version}"
        if event.machine_id:
            head += f"，机器 {event.machine_id}"
        head += "）"
    if reason:
        head += f"：{str(reason)[:200]}"
    return head[:500]


@require_POST
@roles_required("teacher", "admin")
def create_ticket_from_event(request, event_id: int):
    """POST /api/telemetry/errors/<id>/ticket/ —— 从一条错误建工单。

    同一 correlation_id 只建一张（幂等）：已有则 200 返回既有工单，
    新建则 201。教师浏览器调用需带 CSRF token（与 feedback_transition 一致）。
    """
    try:
        event = ClientEvent.objects.get(id=event_id)
    except ClientEvent.DoesNotExist:
        return JsonResponse({"error": "not_found"}, status=404)
    try:
        data = json.loads(request.body.decode("utf-8")) if request.body else {}
    except (ValueError, UnicodeDecodeError):
        return JsonResponse({"error": "invalid_json"}, status=400)
    if not isinstance(data, dict):
        return JsonResponse({"error": "body must be an object"}, status=400)
    category = data.get("category")
    if category not in FEEDBACK_CATEGORIES:
        return JsonResponse(
            {"error": "invalid_category", "allowed": list(FEEDBACK_CATEGORIES)}, status=400
        )
    content = str(data.get("content") or "").strip()[:5000]
    if not content:
        content = _auto_summary(event)
    if event.correlation_id:
        existing = FeedbackTicket.objects.filter(correlation_id=event.correlation_id).first()
        if existing:
            return JsonResponse(
                {
                    "ticket_id": existing.id,
                    "status": existing.status,
                    "existing": True,
                    "correlation_id": existing.correlation_id,
                },
                status=200,
            )
    ticket = FeedbackTicket.objects.create(
        student_id=event.student_id,
        category=category,
        content=content,
        context={
            "source": "error_log",
            "event_id": event.id,
            "fingerprint": event.fingerprint,
            "event_type": event.event_type,
            "machine_id": event.machine_id,
            "app_version": event.app_version,
        },
        correlation_id=event.correlation_id,
        status=FeedbackStatus.PENDING,
    )
    FeedbackStatusLog.objects.create(
        ticket=ticket,
        from_status="",
        to_status=FeedbackStatus.PENDING,
        operator=request.user.get_username() or "teacher",
    )
    return JsonResponse(
        {
            "ticket_id": ticket.id,
            "status": ticket.status,
            "existing": False,
            "correlation_id": ticket.correlation_id,
        },
        status=201,
    )
