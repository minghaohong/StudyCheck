# -*- coding: utf-8 -*-
"""只读教师写拦截中间件（SC-01b）。

挂在 AuthenticationMiddleware 之后。只读教师账号：
安全方法（GET/HEAD/OPTIONS）放行，写方法一律 403（登出除外）。
API 请求返回 JSON 403，页面请求走 PermissionDenied（403.html 会显示原因）。
"""
from django.core.exceptions import PermissionDenied
from django.http import JsonResponse
from django.urls import reverse

from accounts.models import is_readonly_teacher

SAFE_METHODS = {"GET", "HEAD", "OPTIONS"}
READONLY_DENIED_MESSAGE = "只读教师账号仅可查看，不能修改数据。"


class ReadOnlyTeacherMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        user = getattr(request, "user", None)
        if (
            user is not None
            and getattr(user, "is_authenticated", False)
            and is_readonly_teacher(user)
            and request.method not in SAFE_METHODS
            and not self._is_allowed_write(request)
        ):
            self._audit_denied(request)
            if self._looks_like_api(request):
                return JsonResponse(
                    {"ok": False, "error": "readonly_forbidden", "message": READONLY_DENIED_MESSAGE},
                    status=403,
                )
            raise PermissionDenied(READONLY_DENIED_MESSAGE)
        return self.get_response(request)

    @staticmethod
    def _is_allowed_write(request):
        """白名单：登录与登出必须能走（登录时用户还是匿名，本来就不拦；登出必须放行）。"""
        try:
            allowed = {reverse("login"), reverse("logout")}
        except Exception:
            allowed = {"/login/", "/logout/"}
        return request.path in allowed

    @staticmethod
    def _looks_like_api(request):
        path = request.path or ""
        if "/api/" in path:
            return True
        accept = request.META.get("HTTP_ACCEPT") or ""
        return "application/json" in accept

    @staticmethod
    def _audit_denied(request):
        """拦截记一条操作日志；写失败时吞掉，绝不影响 403 本身。"""
        try:
            from .admin_audit import log_admin_action

            log_admin_action(
                operator=request.user,
                action="readonly_write_denied",
                target_label=f"{request.method} {request.path}",
                reason="只读账号写拦截",
                detail={},
                request=request,
            )
        except Exception:
            pass
