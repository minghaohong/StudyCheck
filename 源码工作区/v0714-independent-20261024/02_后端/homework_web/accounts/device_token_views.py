# -*- coding: utf-8 -*-
"""M6(SC-05): 设备令牌签发 / 核验 / 撤销 / 统计。

只做加法：旧共享令牌路径（receiver 的 api_token / admin_token /
legacy_api_token）一律不动；设备令牌是新增的第二条认证路。

- 签发：学生凭账号密码或一次性激活码 + device_id 领令牌，原文只返回一次。
- 核验：接收端（receiver）凭内部密钥调本接口，把令牌换成学生身份；
  内部密钥只走环境变量 DEVICE_TOKEN_VERIFY_SECRET，现读现用，不进
  settings、不进代码、不进日志（M5 同款做法）。
- 撤销：学生本人或管理员撤销设备，下次请求即 401。
- 统计：staff 可见的过渡期统计页（设备令牌数 + 新旧两种认证的提交量）。
"""
from __future__ import annotations

import json
import os
import sqlite3
from datetime import timedelta

from django.conf import settings
from django.contrib.auth import authenticate
from django.contrib.auth.decorators import login_required
from django.contrib.admin.views.decorators import staff_member_required
from django.core.cache import cache
from django.db.models import Count, Q
from django.http import JsonResponse
from django.utils import timezone
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_POST

from .models import ActivationCode, DeviceToken, Profile

VERIFY_SECRET_ENV = "DEVICE_TOKEN_VERIFY_SECRET"
ISSUE_FAIL_LIMIT = 10
ISSUE_FAIL_WINDOW_SECONDS = 600


def _json_body(request) -> dict:
    try:
        data = json.loads(request.body.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError, AttributeError):
        return {}
    return data if isinstance(data, dict) else {}


def _fail_key(request, username: str) -> str:
    ip = str(request.META.get("REMOTE_ADDR") or "")
    return f"device-token-issue-fails:{ip}:{username}"


def _too_many_failures(request, username: str) -> bool:
    return int(cache.get(_fail_key(request, username)) or 0) >= ISSUE_FAIL_LIMIT


def _record_failure(request, username: str) -> None:
    key = _fail_key(request, username)
    cache.set(key, int(cache.get(key) or 0) + 1, ISSUE_FAIL_WINDOW_SECONDS)


@csrf_exempt
@require_POST
def issue_device_token(request):
    """签发设备令牌：{username, device_id} + password 或 activation_code。"""
    data = _json_body(request)
    username = str(data.get("username") or "").strip()
    device_id = str(data.get("device_id") or "").strip()
    device_label = str(data.get("device_label") or "").strip()[:120]
    if not username or not device_id or len(device_id) > 128:
        return JsonResponse({"ok": False, "error": "invalid_request"}, status=400)
    if _too_many_failures(request, username):
        return JsonResponse({"ok": False, "error": "too_many_attempts"}, status=429)

    user = None
    auth_mode = None
    password = data.get("password")
    code = str(data.get("activation_code") or "").strip()
    if password:
        user = authenticate(request, username=username, password=str(password))
        auth_mode = DeviceToken.AuthMode.PASSWORD
    elif code:
        candidate = (
            ActivationCode.objects.filter(code_hash=ActivationCode.hash_code(code))
            .select_related("user")
            .first()
        )
        if (
            candidate is not None
            and candidate.user.username == username
            and candidate.is_usable()
        ):
            user = candidate.user
            auth_mode = DeviceToken.AuthMode.ACTIVATION_CODE
            candidate.mark_used()
    if user is None or not user.is_active:
        # 故意不区分“账号不存在 / 密码错 / 激活码错”，避免枚举账号。
        _record_failure(request, username)
        return JsonResponse({"ok": False, "error": "invalid_credentials"}, status=401)

    instance, raw = DeviceToken.issue(
        user=user, device_id=device_id, auth_mode=auth_mode, device_label=device_label
    )
    return JsonResponse(
        {
            "ok": True,
            "token": raw,
            "device_id": instance.device_id,
            "auth_mode": instance.auth_mode,
            "created_at": instance.created_at.isoformat(),
        }
    )


@csrf_exempt
@require_POST
def verify_device_token(request):
    """供接收端内部调用：把设备令牌换成学生身份。

    认证：请求头 X-Internal-Secret 必须等于环境变量
    DEVICE_TOKEN_VERIFY_SECRET；未配置该变量时接口直接 503（功能关闭）。
    """
    secret = os.environ.get(VERIFY_SECRET_ENV, "").strip()
    if not secret:
        return JsonResponse({"ok": False, "error": "verify_not_configured"}, status=503)
    presented = str(request.headers.get("X-Internal-Secret") or "").strip()
    if not presented or presented != secret:
        return JsonResponse({"ok": False, "error": "forbidden"}, status=403)
    raw = str(_json_body(request).get("token") or "").strip()
    if not raw:
        return JsonResponse({"ok": False, "error": "invalid_token"}, status=401)
    token = (
        DeviceToken.objects.filter(token_hash=DeviceToken.hash_token(raw))
        .select_related("user")
        .first()
    )
    if token is None or not token.is_active or not token.user.is_active:
        return JsonResponse({"ok": False, "error": "invalid_token"}, status=401)
    token.mark_used()
    profile = getattr(token.user, "profile", None)
    return JsonResponse(
        {
            "ok": True,
            "user_id": token.user.pk,
            "username": token.user.username,
            "student_name": getattr(profile, "student_name", "") or "",
            "school_name": getattr(profile, "school_name", "") or "",
            "role": getattr(profile, "role", "") or "",
            "device_id": token.device_id,
        }
    )


@login_required
@require_POST
def revoke_device_token(request, token_id):
    """撤销一台设备：本人或管理员可操作；撤销后该令牌下次请求即 401。"""
    try:
        token = DeviceToken.objects.get(pk=token_id)
    except DeviceToken.DoesNotExist:
        return JsonResponse({"ok": False, "error": "not_found"}, status=404)
    if token.user != request.user and not request.user.is_staff:
        return JsonResponse({"ok": False, "error": "forbidden"}, status=403)
    token.revoke()
    return JsonResponse({"ok": True, "revoked": True})


@login_required
def list_device_tokens(request):
    """列出本人名下的设备令牌（只给元数据，永远不返回令牌原文）。"""
    tokens = DeviceToken.objects.filter(user=request.user).order_by("-created_at")
    return JsonResponse(
        {
            "ok": True,
            "tokens": [
                {
                    "id": token.pk,
                    "device_id": token.device_id,
                    "device_label": token.device_label,
                    "auth_mode": token.auth_mode,
                    "created_at": token.created_at.isoformat(),
                    "last_used_at": token.last_used_at.isoformat()
                    if token.last_used_at
                    else None,
                    "revoked_at": token.revoked_at.isoformat()
                    if token.revoked_at
                    else None,
                    "is_active": token.is_active,
                }
                for token in tokens
            ],
        }
    )


def _receiver_auth_counts(days: int = 7) -> dict:
    """读接收端的日计数表（device_auth_daily_counts），算近 N 天新旧认证提交量。

    表由接收端 M6 改造后写；表/库不存在时返回 None（不报错、不阻塞统计页）。
    只读打开，绝不建表、不写库。
    """
    path = settings.REVIEW_DATABASE_PATH
    try:
        if not path.is_file():
            return {"legacy": None, "device": None, "available": False}
        since = (timezone.now() - timedelta(days=days)).date().isoformat()
        conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
        try:
            rows = conn.execute(
                "SELECT auth_method, COALESCE(SUM(submissions), 0) FROM "
                "device_auth_daily_counts WHERE day >= ? GROUP BY auth_method",
                (since,),
            ).fetchall()
        finally:
            conn.close()
    except (sqlite3.Error, OSError):
        return {"legacy": None, "device": None, "available": False}
    totals = {"legacy": 0, "device": 0}
    for method, total in rows:
        if method in totals:
            totals[method] = int(total)
    totals["available"] = True
    return totals


@staff_member_required
def token_stats(request):
    """过渡期统计（staff 可见）：按设备去重的设备数 + 近 7 天新旧认证提交量。

    设备数按 device_id 去重（不是按令牌行数、不是按提交量）：
    同一台设备换账号会产生多个令牌行，但 device_id 只有一个；反过来
    一个学生多台设备时，设备数 > 学生数。旧共享令牌的请求不带设备
    标识，无法按设备去重，legacy_transition_devices 给 None 并写明原因。
    """
    counts = _receiver_auth_counts(days=7)
    return JsonResponse(
        {
            "ok": True,
            "device_tokens_active": DeviceToken.objects.filter(
                revoked_at__isnull=True
            ).count(),
            "device_tokens_revoked": DeviceToken.objects.filter(
                revoked_at__isnull=False
            ).count(),
            # 按设备 ID 去重的设备数（M6 SC-05-3 收口：旧口径只给了提交量）。
            "devices_active": DeviceToken.objects.filter(
                revoked_at__isnull=True
            )
            .values("device_id")
            .distinct()
            .count(),
            "devices_revoked": DeviceToken.objects.filter(
                revoked_at__isnull=False
            )
            .values("device_id")
            .distinct()
            .count(),
            "students_total": _student_base().count(),
            "students_with_active_device": _student_base()
            .annotate(active_devices=Count(
                "user__device_tokens",
                filter=Q(user__device_tokens__revoked_at__isnull=True),
                distinct=True,
            ))
            .filter(active_devices__gt=0)
            .count(),
            "students_without_device_token": _student_base()
            .annotate(total_devices=Count("user__device_tokens", distinct=True))
            .filter(total_devices=0)
            .count(),
            # 旧共享令牌的请求不带设备标识，无法按设备去重；这里给 None
            # 并写明原因，与 M1 盘点结论一致（过渡期仍以提交量趋势跟踪）。
            "legacy_transition_devices": None,
            "legacy_transition_note": (
                "旧共享令牌不带设备标识，无法按设备去重；"
                "过渡期以 legacy_submissions_7d 提交量趋势跟踪。"
            ),
            "device_tokens_by_auth_mode": {
                mode: DeviceToken.objects.filter(
                    revoked_at__isnull=True, auth_mode=mode
                ).count()
                for mode, _label in DeviceToken.AuthMode.choices
            },
            "activation_codes_unused": ActivationCode.objects.filter(
                used_at__isnull=True, expires_at__gt=timezone.now()
            ).count(),
            # 旧共享令牌的请求不带设备标识，无法按设备去重；这里给提交量趋势，
            # 与 M1 盘点结论一致（设备 distinct 数给不出，因库里无设备标识）。
            "legacy_submissions_7d": counts["legacy"],
            "device_submissions_7d": counts["device"],
            "receiver_counts_available": counts["available"],
        }
    )


def _student_base():
    """统计口径里的“学生”：Profile 角色为学生，且不是教职工/超级用户。

    Profile 在建账号时自动建、默认角色就是学生（含管理员账号也会自动
    建一条学生角色的 Profile），所以必须把 staff / superuser 排除掉，
    否则分母会把管理员也算成学生。
    """
    return Profile.objects.filter(
        role=Profile.Role.STUDENT, user__is_staff=False, user__is_superuser=False
    )
