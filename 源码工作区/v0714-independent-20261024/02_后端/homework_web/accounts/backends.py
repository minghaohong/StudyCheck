# -*- coding: utf-8 -*-
"""带登录失败锁定的认证后端（SC-01b，django-axes 等效实现的一部分）。

settings.AUTHENTICATION_BACKENDS 指向本后端；教师登录、学生登录、
Django admin 登录都走 authenticate()，一次覆盖。
"""
from django.contrib.auth.backends import ModelBackend

from .login_lockout import get_client_ip, is_locked


class LockoutBackend(ModelBackend):
    """已锁定的账号直接拒绝，不验密码。"""

    def authenticate(self, request, username=None, password=None, **kwargs):
        if username and is_locked(username, get_client_ip(request)):
            return None
        return super().authenticate(request, username=username, password=password, **kwargs)
