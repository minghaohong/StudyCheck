"""E 测试后台视图（P0）。

页面：总览 / 全部板块提交 / 提交详情 / 测试任务 / 审计 / 账号管理 / 首次改密。
写操作全部记录审计；测试任务 P0 仅登记（P1 由低权限 runner 执行）。
"""
import json
import secrets
from datetime import datetime, timedelta, timezone

from django.conf import settings
from django.contrib import messages
from django.contrib.auth import get_user_model, update_session_auth_hash
from django.contrib.auth.hashers import make_password
from django.core.exceptions import PermissionDenied
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone as tz

from .access import (
    active_profile_or_deny,
    member_profile_for,
    password_changed_required,
    record_audit,
    require_role,
)
from .models import (
    MODULE_LABELS,
    AuditEvent,
    MemberProfile,
    ModuleVersionSummary,
    OneTimePassword,
    Roles,
    RollbackRequest,
    SubmissionRecord,
    TestReportLink,
    TestTask,
)
from .services import mech_state
from .services.task_runner import TaskExecutionError, enqueue_task

# P1 runner 已实际支持的固定动作；未实现动作不对用户开放。
ALLOWED_ACTIONS = [
    "run_gate",
    "hermes_check",
    "approve_review",
]

USER_MODEL = get_user_model()
PENDING_STATUSES = ("RECEIVED", "NEEDS_REVIEW", "CANDIDATE", "READY", "OBSERVING")


@require_role(Roles.TESTER, Roles.RELEASE_MANAGER, Roles.ADMIN)
@password_changed_required
def dashboard(request):
    """E 测试总览（只读）。"""
    try:
        summary = mech_state.read_state_summary()
    except mech_state.MechStateError as exc:
        summary = {"available": False, "reason": str(exc), "checked_at": ""}
    context = {
        "summary": summary,
        "events": mech_state.list_events(40),
        "disk_usage": mech_state.disk_usage(),
        "submission_count": SubmissionRecord.objects.count(),
        "pending_count": SubmissionRecord.objects.filter(
            status__in=PENDING_STATUSES
        ).count(),
        "failed_count": SubmissionRecord.objects.filter(status="REJECTED").count(),
        "recent_tasks": TestTask.objects.all()[:10],
        "versions": ModuleVersionSummary.objects.all()[:20],
        "module_labels": MODULE_LABELS,
        "nav": "dashboard",
    }
    return render(request, "collab_console/dashboard.html", context)


@require_role(Roles.TESTER, Roles.RELEASE_MANAGER, Roles.ADMIN)
@password_changed_required
def submissions(request):
    """全部板块提交列表（脱敏：不含包内容）。"""
    module_id = request.GET.get("module", "").strip().upper()
    status = request.GET.get("status", "").strip().upper()
    records = SubmissionRecord.objects.all()
    if module_id in MODULE_LABELS:
        records = records.filter(module_id=module_id)
    if status:
        records = records.filter(status=status)
    context = {
        "records": records[:200],
        "module_id": module_id,
        "status": status,
        "module_labels": MODULE_LABELS,
        "statuses": ["RECEIVED", "NEEDS_REVIEW", "CANDIDATE", "READY", "OBSERVING", "STABLE", "REJECTED", "ROLLED_BACK", "FROZEN"],
        "nav": "submissions",
    }
    return render(request, "collab_console/submissions.html", context)


@require_role(Roles.TESTER, Roles.RELEASE_MANAGER, Roles.ADMIN)
@password_changed_required
def submission_detail(request, submission_id):
    """提交详情：登记信息 + 测试报告（只读）。"""
    record = get_object_or_404(SubmissionRecord, submission_id=submission_id)
    context = {
        "record": record,
        "reports": record.reports.all(),
        "module_label": MODULE_LABELS.get(record.module_id, record.module_id),
        "nav": "submissions",
    }
    return render(request, "collab_console/submission_detail.html", context)


@require_role(Roles.TESTER, Roles.RELEASE_MANAGER, Roles.ADMIN)
@password_changed_required
def tasks(request):
    """测试任务列表 + 创建（固定动作白名单）。"""
    error = ""
    if request.method == "POST":
        action = request.POST.get("action", "").strip()
        event_id = request.POST.get("event_id", "").strip()
        if action not in ALLOWED_ACTIONS:
            error = "动作不在白名单内。"
        elif action == "approve_review" and not (
            active_profile_or_deny(request).has_role(Roles.ADMIN)
            or active_profile_or_deny(request).has_role(Roles.RELEASE_APPROVER)
        ):
            error = "只有管理员或发布审批人可以批准待确认变更。"
        elif not event_id:
            error = "缺少提交编号。"
        else:
            try:
                task, created = enqueue_task(
                    action=action,
                    event_id=event_id,
                    requested_by=request.user.get_username(),
                    idempotency_key=request.POST.get("idempotency_key", ""),
                    payload={"action": action, "event_id": event_id},
                )
            except TaskExecutionError as exc:
                error = str(exc)
                task = None
            if task is None:
                context = {
                    "tasks": TestTask.objects.all()[:100], "allowed_actions": ALLOWED_ACTIONS,
                    "error": error, "nav": "tasks",
                }
                return render(request, "collab_console/tasks.html", context)
            record_audit(
                request,
                "create_test_task",
                target=task.task_id,
                after=f"{action}@{event_id}",
                result="queued" if created else "deduplicated",
            )
            messages.success(request, f"测试任务{'已创建' if created else '已复用'}：{task.task_id}")
            return redirect("collab:tasks")
    context = {
        "tasks": TestTask.objects.all()[:100],
        "allowed_actions": ALLOWED_ACTIONS,
        "error": error,
        "nav": "tasks",
    }
    return render(request, "collab_console/tasks.html", context)


@require_role(Roles.TESTER, Roles.RELEASE_MANAGER, Roles.ADMIN)
@password_changed_required
def audit(request):
    """审计记录（只读，不可编辑/删除）。"""
    action = request.GET.get("action", "").strip()
    records = AuditEvent.objects.all()
    if action:
        records = records.filter(action=action)
    context = {
        "records": records[:200],
        "actions": sorted(
            AuditEvent.objects.values_list("action", flat=True).distinct()
        ),
        "selected_action": action,
        "nav": "audit",
    }
    return render(request, "collab_console/audit.html", context)


@require_role(Roles.ADMIN)
@password_changed_required
def accounts(request):
    """管理员：后台账号管理（创建/停用/重新生成初始密码）。"""
    error = ""
    created = None
    if request.method == "POST":
        op = request.POST.get("op", "")
        username = request.POST.get("username", "").strip()
        if op == "create":
            display_name = request.POST.get("display_name", "").strip()
            roles = ",".join(
                role for role in request.POST.getlist("roles") if role in
                {r for r, _ in Roles.CHOICES}
            ) or Roles.MEMBER
            if not username:
                error = "用户名不能为空。"
            elif USER_MODEL.objects.filter(username=username).exists():
                error = f"用户名 {username} 已存在。"
            else:
                temp_password = _generate_initial_password()
                user = USER_MODEL.objects.create_user(
                    username=username, password=temp_password, is_staff=True
                )
                MemberProfile.objects.create(
                    user=user,
                    display_name=display_name or username,
                    roles=roles,
                    must_change_password=True,
                )
                _store_otp(user, temp_password)
                record_audit(
                    request,
                    "create_member_account",
                    target=username,
                    after=f"roles={roles}",
                    result="ok",
                )
                created = {"username": username, "initial_password": temp_password}
        elif op == "disable":
            target = USER_MODEL.objects.filter(username=username).first()
            if target is None:
                error = "账号不存在。"
            elif target == request.user:
                error = "不能停用自己的账号。"
            else:
                target.is_active = False
                target.save()
                record_audit(
                    request, "disable_account", target=username, result="ok"
                )
                messages.success(request, f"已停用 {username}")
        elif op == "reset_password":
            target = USER_MODEL.objects.filter(username=username).first()
            if target is None:
                error = "账号不存在。"
            else:
                temp_password = _generate_initial_password()
                target.set_password(temp_password)
                target.save()
                profile = member_profile_for(target) or MemberProfile.objects.create(
                    user=target, must_change_password=True
                )
                profile.must_change_password = True
                profile.save()
                _store_otp(target, temp_password)
                record_audit(
                    request, "reset_password", target=username, result="ok"
                )
                created = {"username": username, "initial_password": temp_password}
    context = {
        "profiles": MemberProfile.objects.select_related("user").order_by("user__username"),
        "role_choices": Roles.CHOICES,
        "error": error,
        "created": created,
        "nav": "accounts",
    }
    return render(request, "collab_console/accounts.html", context)


@active_profile_or_deny
def change_password(request):
    """首次登录强制改密 / 主动改密（不经 password_changed_required，避免拦截本页 POST）。"""
    profile = member_profile_for(request.user)
    if request.method == "POST":
        old = request.POST.get("old_password", "")
        new = request.POST.get("new_password", "")
        confirm = request.POST.get("confirm_password", "")
        if not request.user.check_password(old):
            messages.error(request, "原密码不正确。")
        elif len(new) < 10:
            messages.error(request, "新密码至少 10 位。")
        elif new != confirm:
            messages.error(request, "两次输入的新密码不一致。")
        else:
            request.user.set_password(new)
            request.user.save()
            update_session_auth_hash(request, request.user)
            profile.must_change_password = False
            profile.save()
            _mark_otp_used(request.user)
            record_audit(
                request, "change_password", target=request.user.get_username(), result="ok"
            )
            messages.success(request, "密码已更新。")
            return redirect("collab:dashboard")
    context = {"nav": "account", "must_change": profile.must_change_password}
    return render(request, "collab_console/change_password.html", context)


def _generate_initial_password(length: int = 14) -> str:
    """生成一次性初始密码（字母+数字，不含易混淆字符）。"""
    alphabet = "abcdefghjkmnpqrstuvwxyzABCDEFGHJKMNPQRSTUVWXYZ23456789"
    return "".join(secrets.choice(alphabet) for _ in range(length))


def _store_otp(user, plain_password: str) -> None:
    """存一次性密码哈希（明文仅交付一次，不落库）。"""
    OneTimePassword.objects.filter(user=user).update(used_at=tz.now())
    OneTimePassword.objects.create(
        user=user,
        token_hash=make_password(plain_password),
        expires_at=tz.now() + timedelta(days=7),
    )


def _mark_otp_used(user) -> None:
    otp = (
        OneTimePassword.objects.filter(user=user, used_at__isnull=True)
        .order_by("-created_at")
        .first()
    )
    if otp is not None:
        otp.used_at = tz.now()
        otp.save(update_fields=["used_at"])
