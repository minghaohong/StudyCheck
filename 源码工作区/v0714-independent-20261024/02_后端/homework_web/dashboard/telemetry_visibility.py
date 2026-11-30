# -*- coding: utf-8 -*-
"""SC-34 / Gate 5：telemetry 事件的教师只读可见性端点。

用途：把“事件已入库、H2 能聚合出来”从 ORM/脚本层推进到教师浏览器可访问的
只读接口。只读、只查、不写；不暴露学生姓名/学校，不暴露 payload 里可能出现的
崩溃栈全文。教师/管理员登录后才可访问。
"""

from __future__ import annotations

import json
from typing import Any

from django.http import JsonResponse
from django.views.decorators.http import require_GET

from .access import roles_required
from telemetry.models import ClientEvent, EventFingerprint
from .repair_queue import build_repair_queue


def _safe_payload(payload: dict[str, Any]) -> dict[str, Any]:
    """看板定位只需错误摘要；不回传完整崩溃栈/作答内容。"""
    allowed = ("course", "bvid", "p", "failure_reason", "reason_code", "exception")
    return {key: payload.get(key) for key in allowed if key in payload}


@require_GET
@roles_required("teacher", "admin")
def telemetry_visibility(request):
    """按 correlation_id / fingerprint / dedup_key 查事件与 H2 聚合结果。"""
    correlation_id = (request.GET.get("correlation_id") or "").strip()
    fingerprint = (request.GET.get("fingerprint") or "").strip()
    dedup_key = (request.GET.get("dedup_key") or "").strip()
    if not correlation_id and not fingerprint and not dedup_key:
        return JsonResponse({"error": "missing_identifier"}, status=400)

    qs = ClientEvent.objects.all()
    event = None
    if correlation_id:
        event = qs.filter(correlation_id=correlation_id).order_by("-created_at").first()
    if event is None and dedup_key:
        event = qs.filter(dedup_key=dedup_key).first()
    if event is None and fingerprint:
        event = qs.filter(fingerprint=fingerprint).order_by("-created_at").first()
    if event is None:
        return JsonResponse({"error": "not_found"}, status=404)

    # fingerprint 一定会落库；correlation_id/dedup_key 查到后再回填，保证返回标识完整。
    fingerprint = fingerprint or event.fingerprint
    aggregate = EventFingerprint.objects.filter(fingerprint=fingerprint).first()

    # 只把该 fingerprint 的视频事件喂给 H2；crash/log 不进视频队列，避免误造“other”。
    related = list(
        ClientEvent.objects.filter(
            fingerprint=fingerprint, event_type="video_error"
        ).order_by("created_at")
    )
    queue_items = build_repair_queue(related)
    matched = next(
        (
            item
            for item in queue_items
            if item.get("assignment_id") == event.assignment_id
            and item.get("bvid") == (event.payload or {}).get("bvid")
            and str(item.get("p")) == str((event.payload or {}).get("p"))
        ),
        None,
    )

    return JsonResponse(
        {
            "event": {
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
            },
            "aggregate": {
                "fingerprint": aggregate.fingerprint if aggregate else event.fingerprint,
                "count": aggregate.count if aggregate else 0,
                "first_seen": aggregate.first_seen.isoformat() if aggregate else None,
                "last_seen": aggregate.last_seen.isoformat() if aggregate else None,
            },
            "repair_queue_item": matched,
        }
    )
