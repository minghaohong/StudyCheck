# -*- coding: utf-8 -*-
"""管理员操作日志（SC-01b）：统一记录 + 只读查看页。

开除、账号修改、批量评分、发通知/发提醒成功执行后各记一条；
只读账号的写拦截也记一条。只追加、不修改、不删除。
"""
import logging

from django.core.paginator import Paginator
from django.shortcuts import render

from accounts.models import Profile
from .access import roles_required
from .models import AdminActionLog

logger = logging.getLogger(__name__)

PAGE_SIZE = 50


def log_admin_action(*, operator, action, target_label="", reason="", detail=None, request=None):
    """记一条管理员操作日志；失败只记 logger，绝不影响主流程。"""
    try:
        ip_address = None
        if request is not None:
            from accounts.login_lockout import get_client_ip

            ip_address = get_client_ip(request)
        AdminActionLog.objects.create(
            action=action,
            operator=operator if getattr(operator, "pk", None) else None,
            target_label=str(target_label or "")[:240],
            reason=str(reason or "")[:240],
            detail=dict(detail or {}),
            ip_address=ip_address,
        )
    except Exception:
        logger.exception("AdminActionLog 写入失败（action=%s）", action)


@roles_required(Profile.Role.TEACHER, Profile.Role.ADMIN)
def admin_action_log(request):
    """操作日志查看页：教师/管理员只读查看，可按操作类型与操作人筛选。"""
    logs = AdminActionLog.objects.select_related("operator").all()
    action = (request.GET.get("action") or "").strip()
    if action:
        logs = logs.filter(action=action)
    operator = (request.GET.get("operator") or "").strip()
    if operator:
        logs = logs.filter(operator__username__icontains=operator)
    paginator = Paginator(logs, PAGE_SIZE)
    page = paginator.get_page(request.GET.get("page"))
    return render(
        request,
        "dashboard/admin_action_log.html",
        {
            "page_obj": page,
            "action_filter": action,
            "operator_filter": operator,
            "action_choices": AdminActionLog.Action.choices,
        },
    )
