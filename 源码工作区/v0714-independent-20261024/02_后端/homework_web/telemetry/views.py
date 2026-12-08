# -*- coding: utf-8 -*-
"""M5 SC-04b：接收侧视图。

三个端点（契约见 homework_web/docs/client_errors_api.md）：
- POST /api/telemetry/events/            上报事件（批量 ≤50，幂等，限流）
- POST /api/telemetry/log-packages/      上传日志包（≤5MB，返回 FB-日期-编号）
- GET  /api/telemetry/log-packages/<id>/ 下载日志包（仅管理员；教师 403）
"""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import uuid
from datetime import timedelta
from pathlib import Path

from django.conf import settings
from django.db import IntegrityError, transaction
from django.db.models import F
from django.http import FileResponse, JsonResponse
from django.utils import timezone
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_GET, require_POST

from accounts.models import Profile, role_for_user

from .fingerprint import compute_fingerprint
from .models import (
    FEEDBACK_CATEGORIES,
    LEARNING_EVENT_TYPES,
    ClientEvent,
    EventFingerprint,
    FeedbackStatus,
    FeedbackStatusLog,
    FeedbackTicket,
    LogPackage,
)

EVENT_TYPES = {choice.value for choice in ClientEvent.EventType}

# SC-14：学习事件限流单独桶 600 条/小时/机（总协调定稿）；旧三类仍走 30 条桶。
LEARNING_MAX_EVENTS_PER_HOUR_DEFAULT = 600

# SC-14 隐私（服务端二次过滤，与客户端 learning_recorder.sanitize_payload 同步）：
# 作答正文、截屏、按键内容、凭据一律不入库；paste 只留发生标记。
_LEARNING_FORBIDDEN_EXACT_KEYS = {
    "answer_body",
    "answer_text",
    "response_text",
    "answer",
    "screenshot",
    "screenshot_base64",
    "image_base64",
    "keystrokes",
    "key_log",
    "typed_text",
    "password",
    "token",
    "api_key",
    "secret",
    "content",
    "text",
}
_LEARNING_FORBIDDEN_SUBSTRINGS = ("answer", "screenshot", "keystroke", "password", "token", "secret")


def _sanitize_learning_payload(event_type: str, payload: dict) -> dict:
    """学习事件 payload 服务端过滤：paste 只留 {"occurred": True}，其余丢禁记键。"""
    if event_type == "paste":
        return {"occurred": True}
    out = {}
    for key, value in (payload or {}).items():
        lowered = str(key).lower()
        if lowered in _LEARNING_FORBIDDEN_EXACT_KEYS:
            continue
        if any(part in lowered for part in _LEARNING_FORBIDDEN_SUBSTRINGS):
            continue
        out[key] = value[:500] if isinstance(value, str) else value
    return out


def _client_token_ok(request) -> bool:
    """客户端令牌：Bearer <TELEMETRY_API_TOKEN>。

    未登录也能报（崩溃时可能没有会话），但必须带令牌——无令牌 401。
    令牌值只走环境变量，不进代码、不进日志。
    """
    expected = os.getenv("TELEMETRY_API_TOKEN", "")
    if not expected or len(expected) < 16:
        return False
    supplied = request.headers.get("Authorization", "")
    return hmac.compare_digest(supplied, f"Bearer {expected}")


def _token_configured() -> bool:
    return bool(os.getenv("TELEMETRY_API_TOKEN", "")) and len(os.getenv("TELEMETRY_API_TOKEN", "")) >= 16


def _unauthorized():
    if not _token_configured():
        return JsonResponse({"error": "telemetry_not_configured"}, status=503)
    return JsonResponse({"error": "unauthorized"}, status=401)


def _rate_limit_key(event: dict, request) -> str:
    """限流键：机器优先，其次学生，最后客户端 IP。"""
    machine_id = (event.get("machine_id") or "").strip()
    if machine_id:
        return f"machine:{machine_id}"
    student_id = (event.get("student_id") or "").strip()
    if student_id:
        return f"student:{student_id}"
    return f"ip:{request.META.get('REMOTE_ADDR', '')}"


def _learning_limit() -> int:
    return int(getattr(settings, "LEARNING_MAX_EVENTS_PER_HOUR", LEARNING_MAX_EVENTS_PER_HOUR_DEFAULT))


def _events_limit() -> int:
    return int(getattr(settings, "TELEMETRY_MAX_EVENTS_PER_HOUR", 30))


def _over_limit(key: str, extra: int, *, limit: int | None = None, learning: bool | None = None) -> bool:
    """该键过去 1 小时内的已存事件数 + 本批新增数是否超过上限。

    learning=True 只数学习事件、False 只数旧三类、None 数全部（旧行为）。
    """
    if limit is None:
        limit = _events_limit()
    since = timezone.now() - timedelta(hours=1)
    if key.startswith("machine:"):
        query = ClientEvent.objects.filter(
            machine_id=key[len("machine:"):], created_at__gte=since
        )
    elif key.startswith("student:"):
        query = ClientEvent.objects.filter(
            student_id=key[len("student:"):], created_at__gte=since
        )
    else:
        # 无机器、无学生标识的请求无法按身份限流：按 IP 不做库内计数，
        # 本批自身不超过上限即放行（这类请求本就不该成为上报主力）。
        return extra > limit
    if learning is True:
        query = query.filter(event_type__in=LEARNING_EVENT_TYPES)
    elif learning is False:
        query = query.exclude(event_type__in=LEARNING_EVENT_TYPES)
    return query.count() + extra > limit


def _parse_event(raw, index: int):
    """校验一条事件，返回 (cleaned, error)。"""
    if not isinstance(raw, dict):
        return None, f"events[{index}] must be an object"
    event_type = raw.get("event_type")
    if event_type not in EVENT_TYPES:
        return None, f"events[{index}].event_type must be one of {sorted(EVENT_TYPES)}"
    payload = raw.get("payload", {})
    if payload is None:
        payload = {}
    if not isinstance(payload, dict):
        return None, f"events[{index}].payload must be an object"
    if event_type in LEARNING_EVENT_TYPES:
        payload = _sanitize_learning_payload(event_type, payload)
    cleaned = {
        "event_type": event_type,
        "student_id": str(raw.get("student_id") or "")[:64],
        "machine_id": str(raw.get("machine_id") or "")[:128],
        "assignment_id": str(raw.get("assignment_id") or "")[:128],
        "app_version": str(raw.get("app_version") or "")[:32],
        "payload": payload,
        "dedup_key": raw.get("dedup_key"),
        # R2 T-A1A2（廖版并集）：correlation_id 顶层可选字段，串联事件与工单。
        "correlation_id": str(raw.get("correlation_id") or "")[:64],
        "client_event_at": raw.get("client_event_at"),
    }
    if cleaned["dedup_key"] is not None:
        cleaned["dedup_key"] = str(cleaned["dedup_key"])[:128]
    return cleaned, None


@csrf_exempt
@require_POST
def post_events(request):
    if not _client_token_ok(request):
        return _unauthorized()
    try:
        body = json.loads(request.body.decode("utf-8"))
    except (ValueError, UnicodeDecodeError):
        return JsonResponse({"error": "invalid_json"}, status=400)
    if isinstance(body, dict) and "events" in body:
        raw_events = body["events"]
    elif isinstance(body, dict):
        raw_events = [body]
    else:
        return JsonResponse({"error": "body must be an object or {\"events\": [...]}"}, status=400)
    if not isinstance(raw_events, list) or not raw_events:
        return JsonResponse({"error": "events must be a non-empty list"}, status=400)
    max_batch = int(getattr(settings, "TELEMETRY_MAX_BATCH_EVENTS", 50))
    if len(raw_events) > max_batch:
        return JsonResponse(
            {"error": "batch_too_large", "max_events": max_batch, "received": len(raw_events)},
            status=400,
        )
    cleaned_events = []
    for index, raw in enumerate(raw_events):
        cleaned, error = _parse_event(raw, index)
        if error:
            return JsonResponse({"error": error}, status=400)
        cleaned_events.append(cleaned)
    # 限流：整批原子拒绝，不存一半。超限返回 429，客户端不报错（L3 约定）。
    # SC-14：学习事件与旧三类分桶计数（学习桶 600/小时/机，旧桶 30/小时/机）。
    per_bucket: dict[tuple[str, bool], int] = {}
    for event in cleaned_events:
        key = _rate_limit_key(event, request)
        is_learning = event["event_type"] in LEARNING_EVENT_TYPES
        bucket = (key, is_learning)
        per_bucket[bucket] = per_bucket.get(bucket, 0) + 1
    for (key, is_learning), extra in per_bucket.items():
        limit = _learning_limit() if is_learning else _events_limit()
        if _over_limit(key, extra, limit=limit, learning=is_learning):
            return JsonResponse(
                {"error": "rate_limited", "limit": limit, "window": "1h"},
                status=429,
            )
    accepted = 0
    deduped = 0
    with transaction.atomic():
        for event in cleaned_events:
            fingerprint = compute_fingerprint(event["event_type"], event["payload"])
            dedup_key = event["dedup_key"] or f"gen-{uuid.uuid4().hex}"
            client_event_at = None
            raw_ts = event["client_event_at"]
            if isinstance(raw_ts, str) and raw_ts:
                try:
                    parsed = timezone.datetime.fromisoformat(raw_ts.replace("Z", "+00:00"))
                    client_event_at = parsed if timezone.is_aware(parsed) else timezone.make_aware(parsed)
                except ValueError:
                    client_event_at = None
            _, created = ClientEvent.objects.get_or_create(
                dedup_key=dedup_key,
                defaults={
                    "event_type": event["event_type"],
                    "student_id": event["student_id"],
                    "machine_id": event["machine_id"],
                    "assignment_id": event["assignment_id"],
                    "app_version": event["app_version"],
                    "payload": event["payload"],
                    "correlation_id": event["correlation_id"],
                    "fingerprint": fingerprint,
                    "client_event_at": client_event_at,
                },
            )
            if not created:
                deduped += 1
                continue
            accepted += 1
            EventFingerprint.objects.update_or_create(
                fingerprint=fingerprint,
                defaults={
                    "event_type": event["event_type"],
                    "sample_payload": event["payload"],
                },
            )
            EventFingerprint.objects.filter(fingerprint=fingerprint).update(
                count=F("count") + 1, last_seen=timezone.now()
            )
    return JsonResponse({"accepted": accepted, "deduped": deduped, "received": len(cleaned_events)})


def _json_body(request):
    """解析 JSON 对象请求体，返回 (body, error_code)。"""
    try:
        body = json.loads(request.body.decode("utf-8"))
    except (ValueError, UnicodeDecodeError):
        return None, "invalid_json"
    if not isinstance(body, dict):
        return None, "body must be an object"
    return body, None


@csrf_exempt
@require_POST
def post_feedback(request):
    """POST /api/feedback/ —— M1a 反馈提交。

    未登录可提交；student_id 可空（定位信息由客户端写进 context）。
    category 必须是 8 类封闭枚举之一，非法直接 400，不 fallback 到 other。
    """
    data, error = _json_body(request)
    if error:
        return JsonResponse({"error": error}, status=400)
    category = data.get("category")
    if category not in FEEDBACK_CATEGORIES:
        return JsonResponse(
            {"error": "invalid_category", "allowed": list(FEEDBACK_CATEGORIES)}, status=400
        )
    context = data.get("context", {})
    if context is None:
        context = {}
    if not isinstance(context, dict):
        return JsonResponse({"error": "invalid_context"}, status=400)
    ticket = FeedbackTicket.objects.create(
        student_id=str(data.get("student_id") or "")[:64],
        category=category,
        content=str(data.get("content") or "")[:5000],
        context=context,
        correlation_id=str(data.get("correlation_id") or "")[:64],
        status=FeedbackStatus.PENDING,
    )
    FeedbackStatusLog.objects.create(
        ticket=ticket, from_status="", to_status=FeedbackStatus.PENDING, operator="student"
    )
    return JsonResponse(
        {
            "ticket_id": ticket.id,
            "status": ticket.status,
            "created_at": ticket.created_at.isoformat(),
        },
        status=201,
    )


@require_GET
def my_feedback(request):
    """GET /api/feedback/mine/?student_id=xxx —— 学生查自己的工单（只读）。"""
    sid = request.GET.get("student_id", "").strip()
    if not sid:
        return JsonResponse({"error": "missing_student_id"}, status=400)
    rows = FeedbackTicket.objects.filter(student_id=sid).values(
        "id", "category", "content", "status", "correlation_id", "reply", "created_at", "updated_at"
    )[:100]
    items = []
    for row in rows:
        row = dict(row)
        row["created_at"] = row["created_at"].isoformat()
        row["updated_at"] = row["updated_at"].isoformat()
        items.append(row)
    return JsonResponse({"items": items})


def _next_package_id() -> str:
    """FB-日期-序号，当天从 0001 起按已有包数递增。"""
    today = timezone.now().strftime("%Y%m%d")
    prefix = f"FB-{today}-"
    existing = LogPackage.objects.filter(package_id__startswith=prefix).count()
    return f"{prefix}{existing + 1:04d}"


@csrf_exempt
@require_POST
def upload_log_package(request):
    if not _client_token_ok(request):
        return _unauthorized()
    uploaded = request.FILES.get("file")
    if uploaded is None:
        return JsonResponse({"error": "file is required (multipart field 'file')"}, status=400)
    max_bytes = int(getattr(settings, "TELEMETRY_MAX_LOG_PACKAGE_BYTES", 5 * 1024 * 1024))
    if uploaded.size > max_bytes:
        return JsonResponse(
            {"error": "package_too_large", "max_bytes": max_bytes, "received": uploaded.size},
            status=413,
        )
    store_dir = Path(getattr(settings, "TELEMETRY_LOG_PACKAGES_DIR"))
    store_dir.mkdir(parents=True, exist_ok=True)
    digest = hashlib.sha256()
    for chunk in uploaded.chunks():
        digest.update(chunk)
    sha256 = digest.hexdigest()
    for _ in range(10):
        package_id = _next_package_id()
        target = store_dir / f"{package_id}.zip"
        if target.exists():
            continue
        try:
            with transaction.atomic():
                package = LogPackage.objects.create(
                    package_id=package_id,
                    filename=uploaded.name[:255],
                    size_bytes=uploaded.size,
                    sha256=sha256,
                    storage_path=str(target),
                    machine_id=str(request.POST.get("machine_id") or "")[:128],
                    student_id=str(request.POST.get("student_id") or "")[:64],
                )
        except IntegrityError:
            continue
        with open(target, "wb") as handle:
            for chunk in uploaded.chunks():
                handle.write(chunk)
        return JsonResponse(
            {"package_id": package.package_id, "size_bytes": package.size_bytes, "sha256": sha256},
            status=201,
        )
    return JsonResponse({"error": "package_id_conflict_retry"}, status=503)


@require_GET
def download_log_package(request, package_id: str):
    if not request.user.is_authenticated:
        return JsonResponse({"error": "unauthorized"}, status=401)
    if role_for_user(request.user) != Profile.Role.ADMIN:
        return JsonResponse({"error": "forbidden"}, status=403)
    try:
        package = LogPackage.objects.get(package_id=package_id)
    except LogPackage.DoesNotExist:
        return JsonResponse({"error": "not_found"}, status=404)
    path = Path(package.storage_path)
    if not path.is_file():
        return JsonResponse({"error": "file_missing"}, status=404)
    response = FileResponse(open(path, "rb"), content_type="application/octet-stream")
    response["Content-Disposition"] = f'attachment; filename="{package.package_id}.zip"'
    return response
