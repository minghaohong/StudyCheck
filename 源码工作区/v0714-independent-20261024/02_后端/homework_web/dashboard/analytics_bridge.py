# -*- coding: utf-8 -*-
"""Authenticated bridge to the loopback-only analytics v2.4.1 service."""

from __future__ import annotations

import os
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from django.http import HttpResponse
from django.shortcuts import redirect

from accounts.models import Profile
from .access import roles_required


@roles_required(Profile.Role.TEACHER, Profile.Role.ADMIN)
def proxy(request, path: str = ""):
    if request.method != "GET":
        return HttpResponse(status=405)
    # The former standalone dashboard is retained only as an internal engine.
    # Teachers use the native unified board so navigation and filters stay one system.
    if not path:
        return redirect("teacher-analytics")
    base = os.getenv("ANALYTICS_SERVICE_URL", "http://127.0.0.1:18840").rstrip("/")
    secret = os.getenv("ANALYTICS_GATEWAY_SECRET", "")
    if len(secret) < 32:
        return HttpResponse("作业分析服务尚未完成安全配置。", status=503, content_type="text/plain; charset=utf-8")
    suffix = f"/{path}" if path else "/"
    query = request.META.get("QUERY_STRING", "")
    url = f"{base}{suffix}" + (f"?{query}" if query else "")
    upstream = Request(url, headers={
        "X-Gateway-Secret": secret,
        "X-Authenticated-User": str(request.user.pk),
        "X-Authenticated-Role": "academic_admin" if request.user.profile.role == Profile.Role.ADMIN else "teacher",
        "Accept": request.headers.get("Accept", "*/*"),
    })
    try:
        with urlopen(upstream, timeout=45) as response:
            body = response.read(12 * 1024 * 1024 + 1)
            if len(body) > 12 * 1024 * 1024:
                return HttpResponse("分析结果过大。", status=502)
            result = HttpResponse(body, status=response.status, content_type=response.headers.get_content_type())
            if response.headers.get_content_charset():
                result["Content-Type"] = response.headers.get("Content-Type")
            if response.headers.get("Content-Disposition"):
                result["Content-Disposition"] = response.headers["Content-Disposition"]
            result["Cache-Control"] = "no-store"
            return result
    except HTTPError as error:
        return HttpResponse(error.read(), status=error.code, content_type=error.headers.get("Content-Type", "application/json"))
    except (URLError, TimeoutError):
        return HttpResponse("作业分析服务暂时不可用。", status=503, content_type="text/plain; charset=utf-8")
