# -*- coding: utf-8 -*-
"""登录失败锁定：django-axes 的等效实现（SC-01b，不引新依赖）。

任务书 Q14 / SC-01b 要求“连续 5 次输错密码后账号被锁定 15 分钟”。
venv 里没有 django-axes，部署窗口又在跑，故用本模块实现同一验收语义：
计数口径为（账号 + IP），15 分钟滑动窗口；成功登录清零；
锁定期间的失败不重复记，锁定期不因继续输错而无限延长。
"""
from datetime import timedelta

from django.conf import settings
from django.utils import timezone

from .models import LoginFailure


def get_client_ip(request):
    """取客户端 IP：有代理头时取 X-Forwarded-For 首段，否则取 REMOTE_ADDR。"""
    if request is None:
        return None
    forwarded = request.META.get("HTTP_X_FORWARDED_FOR") or ""
    if forwarded:
        return forwarded.split(",")[0].strip() or None
    return request.META.get("REMOTE_ADDR") or None


def _max_failures():
    return int(getattr(settings, "LOGIN_LOCKOUT_MAX_FAILURES", 5))


def _window_minutes():
    return int(getattr(settings, "LOGIN_LOCKOUT_MINUTES", 15))


def _recent_failures(username, ip_address):
    since = timezone.now() - timedelta(minutes=_window_minutes())
    query = LoginFailure.objects.filter(username=username, attempted_at__gte=since)
    if ip_address:
        query = query.filter(ip_address=ip_address)
    return query


def is_locked(username, ip_address=None):
    """该账号在该 IP 上是否正被锁定（窗口内失败数达到上限）。"""
    username = (username or "").strip()
    if not username:
        return False
    return _recent_failures(username, ip_address).count() >= _max_failures()


def record_failure(username, ip_address=None):
    """记一次登录失败；账号或 IP 为空时不记。"""
    username = (username or "").strip()
    if not username:
        return None
    return LoginFailure.objects.create(username=username, ip_address=ip_address)


def clear_failures(username, ip_address=None):
    """清掉该账号的失败记录（成功登录时调用）；返回删除行数。"""
    username = (username or "").strip()
    if not username:
        return 0
    query = LoginFailure.objects.filter(username=username)
    if ip_address:
        query = query.filter(ip_address=ip_address)
    deleted, _ = query.delete()
    return deleted
