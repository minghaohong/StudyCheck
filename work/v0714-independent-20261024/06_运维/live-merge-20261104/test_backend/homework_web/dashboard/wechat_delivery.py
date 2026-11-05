"""Restricted pull API for a dedicated Windows WeChat sender."""

from __future__ import annotations

import hashlib
import json
import re
import secrets
from datetime import timedelta

from django.db import transaction
from django.http import JsonResponse
from django.contrib import messages
from django.shortcuts import redirect, render
from django.utils import timezone
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_POST, require_http_methods

from .models import Assignment, MessageGroup, MessageGroupChange, ReportDelivery, StudentGroup, WeChatExecutor
from accounts.models import Profile, role_for_user
from .access import roles_required


LEASE_MINUTES = 5
MAX_RESULT_ERROR = 1000


def enqueue_report(report, content: str) -> tuple[ReportDelivery, bool]:
    """Queue one immutable report revision exactly once."""
    raw = f"daily-report|{report.group_id}|{report.report_date.isoformat()}|{report.revision}|{report.group.channel_id}"
    key = hashlib.sha256(raw.encode("utf-8")).hexdigest()
    return ReportDelivery.objects.get_or_create(
        idempotency_key=key,
        defaults={
            "report": report,
            "channel_id": report.group.channel_id,
            "content": str(content),
        },
    )


@require_http_methods(["GET", "POST"])
@roles_required(Profile.Role.TEACHER, Profile.Role.ADMIN)
def status_page(request):
    role = role_for_user(request.user)
    learning_groups = StudentGroup.objects.filter(is_active=True)
    assignments = Assignment.objects.all()
    if role != Profile.Role.ADMIN:
        learning_groups = learning_groups.filter(created_by=request.user)
        assignments = assignments.filter(created_by=request.user)
    if request.method == "POST":
        name = str(request.POST.get("name") or "").strip()
        channel_id = str(request.POST.get("channel_id") or "").strip()
        try:
            hour = int(request.POST.get("report_hour", 19))
            minute = int(request.POST.get("report_minute", 0))
        except (TypeError, ValueError):
            hour, minute = -1, -1
        selected_learning_groups = learning_groups.filter(pk__in=request.POST.getlist("learning_groups"))
        selected_assignments = assignments.filter(pk__in=request.POST.getlist("assignments"))
        if not name or not re.fullmatch(r"[a-z0-9][a-z0-9._-]{2,79}", channel_id):
            messages.error(request, "请填写群名称；稳定渠道标识只能使用 3–80 位小写字母、数字、点、下划线或横线。")
        elif not 0 <= hour <= 23 or not 0 <= minute <= 59:
            messages.error(request, "通报时间无效。")
        elif MessageGroup.objects.filter(channel_id=channel_id).exists():
            messages.error(request, "这个稳定渠道标识已被使用，请勿复用给另一个群。")
        else:
            with transaction.atomic():
                group = MessageGroup.objects.create(
                    name=name,
                    channel_id=channel_id,
                    report_hour=hour,
                    report_minute=minute,
                    is_active=False,
                    created_by=request.user,
                )
                group.learning_groups.set(selected_learning_groups)
                group.assignments.set(selected_assignments)
                MessageGroupChange.objects.create(
                    group=group,
                    changed_by=request.user,
                    before={},
                    after={
                        "name": name,
                        "channel_id": channel_id,
                        "report_time": f"{hour:02d}:{minute:02d}",
                        "learning_group_ids": list(selected_learning_groups.values_list("pk", flat=True)),
                        "assignment_ids": list(selected_assignments.values_list("pk", flat=True)),
                        "is_active": False,
                    },
                )
            messages.success(request, "微信群配置已保存，当前保持未启用，不会自动发送。")
            return redirect("teacher-wechat-delivery")
    groups = request.user.created_message_groups.all().order_by("name")
    if role == Profile.Role.ADMIN:
        groups = MessageGroup.objects.all().order_by("name")
    deliveries = (
        ReportDelivery.objects.filter(report__group__in=groups)
        .select_related("report", "report__group", "executor")
        .order_by("-created_at")[:100]
    )
    executors = WeChatExecutor.objects.filter(is_active=True).order_by("name") if role_for_user(request.user) == Profile.Role.ADMIN else ()
    return render(request, "dashboard/wechat_delivery.html", {
        "message_groups": groups,
        "deliveries": deliveries,
        "executors": executors,
        "learning_groups": learning_groups.order_by("school_name", "name"),
        "assignments": assignments.order_by("-updated_at")[:200],
    })


def token_hash(raw: str) -> str:
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def new_executor_token() -> str:
    return "scwx_" + secrets.token_urlsafe(32)


def _executor(request) -> WeChatExecutor | None:
    auth = str(request.headers.get("Authorization") or "")
    if not auth.startswith("Bearer "):
        return None
    raw = auth[7:].strip()
    if not raw:
        return None
    digest = token_hash(raw)
    executor = WeChatExecutor.objects.filter(token_hash=digest, is_active=True).first()
    if executor is None or not secrets.compare_digest(executor.token_hash, digest):
        return None
    executor.last_seen_at = timezone.now()
    executor.save(update_fields=("last_seen_at",))
    return executor


def _json(request) -> dict:
    try:
        value = json.loads(request.body or b"{}")
    except (TypeError, ValueError):
        return {}
    return value if isinstance(value, dict) else {}


@csrf_exempt
@require_POST
def claim(request):
    executor = _executor(request)
    if executor is None:
        return JsonResponse({"ok": False, "error": "unauthorized"}, status=401)
    allowed = [str(item) for item in executor.allowed_channel_ids if str(item).strip()]
    if not allowed:
        return JsonResponse({"ok": True, "task": None})
    now = timezone.now()
    with transaction.atomic():
        # An expired lease has an unknown delivery result. It is never silently
        # requeued because doing so could duplicate a real group message.
        ReportDelivery.objects.select_for_update().filter(
            status=ReportDelivery.Status.RUNNING, lease_until__lt=now
        ).update(
            status=ReportDelivery.Status.NEEDS_REVIEW,
            last_error="执行器租约超时，发送结果不明确，请人工核查后再处理。",
        )
        task = (
            ReportDelivery.objects.select_for_update()
            .filter(status=ReportDelivery.Status.PENDING, channel_id__in=allowed)
            .order_by("created_at", "id")
            .first()
        )
        if task is None:
            return JsonResponse({"ok": True, "task": None})
        task.status = ReportDelivery.Status.RUNNING
        task.executor = executor
        task.attempts += 1
        task.claimed_at = now
        task.lease_until = now + timedelta(minutes=LEASE_MINUTES)
        task.save(update_fields=("status", "executor", "attempts", "claimed_at", "lease_until", "updated_at"))
    return JsonResponse({
        "ok": True,
        "task": {
            "id": task.pk,
            "channel_id": task.channel_id,
            "content": task.content,
            "idempotency_key": task.idempotency_key,
            "lease_until": task.lease_until.isoformat(),
        },
    })


@csrf_exempt
@require_POST
def complete(request, task_id: int):
    executor = _executor(request)
    if executor is None:
        return JsonResponse({"ok": False, "error": "unauthorized"}, status=401)
    payload = _json(request)
    outcome = str(payload.get("outcome") or "").strip()
    if outcome not in {"succeeded", "failed", "unknown"}:
        return JsonResponse({"ok": False, "error": "invalid_outcome"}, status=400)
    with transaction.atomic():
        task = ReportDelivery.objects.select_for_update().filter(pk=task_id, executor=executor).first()
        if task is None:
            return JsonResponse({"ok": False, "error": "task_not_found"}, status=404)
        if task.status != ReportDelivery.Status.RUNNING:
            return JsonResponse({"ok": False, "error": "task_not_running", "status": task.status}, status=409)
        if outcome == "succeeded":
            task.status = ReportDelivery.Status.SUCCEEDED
            task.sent_at = timezone.now()
        elif outcome == "failed":
            task.status = ReportDelivery.Status.FAILED
        else:
            task.status = ReportDelivery.Status.NEEDS_REVIEW
        task.last_error = str(payload.get("error") or "")[:MAX_RESULT_ERROR]
        evidence = payload.get("evidence")
        task.result = evidence if isinstance(evidence, dict) else {}
        task.lease_until = None
        task.save(update_fields=("status", "sent_at", "last_error", "result", "lease_until", "updated_at"))
    return JsonResponse({"ok": True, "status": task.status})
