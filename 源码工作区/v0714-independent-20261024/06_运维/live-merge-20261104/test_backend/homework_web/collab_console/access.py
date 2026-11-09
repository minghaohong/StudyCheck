"""权限装饰器与审计辅助（collab_console）。"""
from datetime import datetime, timezone

from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.http import JsonResponse
from django.shortcuts import redirect
from django.urls import reverse

from .models import AuditEvent, MemberProfile


def member_profile_for(user):
    if not user.is_authenticated:
        return None
    try:
        return user.member_profile
    except MemberProfile.DoesNotExist:
        return None


def active_profile_or_deny(view):
    """要求登录且有启用中的后台身份。"""

    @login_required(login_url="collab:login")
    def wrapper(request, *args, **kwargs):
        profile = member_profile_for(request.user)
        if profile is None or not profile.is_active_member():
            raise PermissionDenied("该账号没有测试后台访问权限。")
        return view(request, *args, **kwargs)

    return wrapper


def require_role(*roles):
    """要求后台身份包含任一指定角色。"""

    def decorator(view):
        @active_profile_or_deny
        def wrapper(request, *args, **kwargs):
            profile = member_profile_for(request.user)
            if not any(profile.has_role(role) for role in roles):
                raise PermissionDenied("该操作需要更高权限。")
            return view(request, *args, **kwargs)

        return wrapper

    return decorator


def password_changed_required(view):
    """E/后台账号首次登录强制修改初始密码。"""

    @active_profile_or_deny
    def wrapper(request, *args, **kwargs):
        profile = member_profile_for(request.user)
        if profile.must_change_password:
            return redirect("collab:change-password")
        return view(request, *args, **kwargs)

    return wrapper


def record_audit(
    request,
    action: str,
    target: str = "",
    before: str = "",
    after: str = "",
    result: str = "",
    note: str = "",
) -> AuditEvent:
    """写一条只追加审计记录。"""
    profile = member_profile_for(request.user)
    roles = ",".join(profile.role_list) if profile else ""
    remote = request.META.get("REMOTE_ADDR", "")
    forwarded = request.META.get("HTTP_X_FORWARDED_FOR", "")
    if forwarded:
        remote = forwarded.split(",")[0].strip()
    return AuditEvent.objects.create(
        actor=request.user.get_username(),
        actor_role=roles,
        action=action,
        target=target,
        request_time=datetime.now(timezone.utc),
        before_state=before,
        after_state=after,
        result=result,
        ip=remote,
        note=note,
    )


def deny_json(view):
    """越权时按请求类型返回 403 页面或 JSON。"""

    def wrapper(request, *args, **kwargs):
        try:
            return view(request, *args, **kwargs)
        except PermissionDenied:
            if request.path.startswith("/api/"):
                return JsonResponse({"ok": False, "error": "forbidden"}, status=403)
            raise

    return wrapper
