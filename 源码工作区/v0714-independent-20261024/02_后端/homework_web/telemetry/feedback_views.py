# -*- coding: utf-8 -*-
"""R2 T-A1A2：M1a 反馈工单教师后台 —— 列表 + 状态流转。

红线：不塞进 dashboard/urls.py（红级禁改）。本文件只放视图逻辑；
若需挂 web 入口，由主控在 REQ 中补路由（见回报）：
    path("teacher/feedback/", feedback_views.feedback_list, name="feedback-list"),
    path("teacher/feedback/<int:ticket_id>/transition/", feedback_views.feedback_transition,
         name="feedback-transition"),
"""

from html import escape
import json

from django.contrib.auth.decorators import login_required
from django.http import HttpResponse, JsonResponse
from django.views.decorators.http import require_POST

from .models import FeedbackStatus, FeedbackStatusLog, FeedbackTicket

# 状态只许前进；closed 为终态。旁支（任意态 → closed）保留廖版口径。
VALID_TRANSITIONS = {
    FeedbackStatus.PENDING: [FeedbackStatus.ACCEPTED, FeedbackStatus.CLOSED],
    FeedbackStatus.ACCEPTED: [FeedbackStatus.FIXED, FeedbackStatus.CLOSED],
    FeedbackStatus.FIXED: [FeedbackStatus.REPLIED, FeedbackStatus.CLOSED],
    FeedbackStatus.REPLIED: [FeedbackStatus.CLOSED],
    FeedbackStatus.CLOSED: [],
}


def transition_status(ticket: FeedbackTicket, to_status: str, operator: str = "", reply=None) -> tuple[bool, str]:
    """推进工单状态并留痕，返回 (是否成功, 错误码)。

    供视图直接调用，也可在测试中直接驱动全链流转（无需教师后台路由）。
    reply 非 None 时一并写入工单回复（错误日志反馈 2026-12-06）。
    """
    if to_status not in FeedbackStatus.values:
        return False, "invalid_status"
    if to_status not in VALID_TRANSITIONS.get(ticket.status, []):
        return False, "invalid_transition"
    from_status = ticket.status
    ticket.status = to_status
    update_fields = ["status", "updated_at"]
    if reply is not None:
        ticket.reply = str(reply)[:5000]
        update_fields.append("reply")
    ticket.save(update_fields=update_fields)
    FeedbackStatusLog.objects.create(
        ticket=ticket,
        from_status=from_status,
        to_status=to_status,
        operator=operator or "admin",
    )
    return True, ""


@login_required
def feedback_list(request):
    """工单列表（HTML 简表，供教师处理）；支持 ?correlation_id=&status=&student_id= 过滤。"""
    qs = FeedbackTicket.objects.all()
    correlation_id = request.GET.get("correlation_id", "").strip()
    if correlation_id:
        qs = qs.filter(correlation_id=correlation_id)
    status = request.GET.get("status", "").strip()
    if status:
        qs = qs.filter(status=status)
    student_id = request.GET.get("student_id", "").strip()
    if student_id:
        qs = qs.filter(student_id=student_id)
    rows = qs[:200]
    parts = [
        "<!doctype html><html lang='zh'><head><meta charset='utf-8'>",
        "<title>反馈工单</title></head><body><h1>反馈工单</h1>",
        "<table border='1' cellpadding='6' cellspacing='0'><tr><th>ID</th><th>分类</th><th>学生</th>",
        "<th>状态</th><th>内容</th><th>关联ID</th><th>时间</th></tr>",
    ]
    for ticket in rows:
        parts.append(
            "<tr><td>{id}</td><td>{category}</td><td>{student}</td>"
            "<td>{status_display}</td><td>{content}</td><td>{cid}</td><td>{created}</td></tr>".format(
                id=escape(str(ticket.id)),
                category=escape(ticket.category),
                student=escape(ticket.student_id),
                status_display=escape(ticket.get_status_display()),
                content=escape((ticket.content or "")[:120]),
                cid=escape(ticket.correlation_id),
                created=escape(ticket.created_at.strftime("%Y-%m-%d %H:%M")),
            )
        )
    parts.append("</table></body></html>")
    return HttpResponse("".join(parts))


@login_required
@require_POST
def feedback_transition(request, ticket_id):
    """POST 状态流转：pending→accepted→fixed→replied→closed，留操作人与时间。

    可选 reply（表单字段或 JSON 体）：有值即写入工单回复（错误日志反馈 2026-12-06）。
    """
    to_status = request.POST.get("to_status", "")
    reply = request.POST.get("reply", "")
    if not reply and request.content_type.startswith("application/json"):
        try:
            body = json.loads(request.body.decode("utf-8"))
            if isinstance(body, dict):
                reply = body.get("reply", "") or ""
        except (ValueError, UnicodeDecodeError):
            reply = ""
    try:
        ticket = FeedbackTicket.objects.get(id=ticket_id)
    except FeedbackTicket.DoesNotExist:
        return JsonResponse({"error": "not_found"}, status=404)
    ok, error = transition_status(
        ticket, to_status, operator=request.user.get_username() or "admin",
        reply=reply if reply else None,
    )
    if not ok:
        return JsonResponse({"error": error, "from": ticket.status}, status=400)
    return JsonResponse({"ticket_id": ticket.id, "status": ticket.status})
