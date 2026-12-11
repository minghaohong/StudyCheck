from django.contrib import messages
from django.contrib.auth import login
from django.contrib.auth.decorators import login_required
from django.contrib.admin.views.decorators import staff_member_required
from django.contrib.auth import get_user_model
from django.contrib.auth.views import LoginView
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.csrf import csrf_failure as default_csrf_failure

from .forms import AccountManagementForm, StudentRegistrationForm
from .login_lockout import get_client_ip, is_locked
from .models import Profile, role_for_user


def csrf_failure(request, reason=""):
    """Recover a stale login form without hiding CSRF errors on other forms."""
    if request.path == reverse("login"):
        return redirect(f'{reverse("login")}?csrf=expired')
    return default_csrf_failure(request, reason=reason)


class RoleAwareLoginView(LoginView):
    """Send users directly to their portal instead of the public-site root."""

    def get_success_url(self):
        requested_url = self.get_redirect_url()
        if requested_url:
            return requested_url

        try:
            from collab_console.access import member_profile_for

            member = member_profile_for(self.request.user)
            if member is not None and member.is_active_member():
                return reverse("collab:dashboard")
        except ImportError:
            pass

        if role_for_user(self.request.user) in {
            Profile.Role.TEACHER,
            Profile.Role.ADMIN,
            Profile.Role.READONLY_TEACHER,
        }:
            return reverse("teacher-dashboard")
        return reverse("student-dashboard")

    def post(self, request, *args, **kwargs):
        """锁定提示（SC-01b）：已锁定的账号先给明确文案，不再走密码校验。"""
        username = (request.POST.get("username") or "").strip()
        if username and is_locked(username, get_client_ip(request)):
            form = self.get_form()
            form.add_error(None, "该账号因连续多次登录失败已被锁定，请 15 分钟后再试。")
            messages.error(request, "该账号因连续多次登录失败已被锁定，请 15 分钟后再试。")
            return self.form_invalid(form)
        return super().post(request, *args, **kwargs)


def register_view(request):
    if request.user.is_authenticated:
        return redirect("dashboard-home")

    form = StudentRegistrationForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        user = form.save()
        login(request, user)
        return redirect("student-dashboard")
    return render(request, "accounts/register.html", {"form": form})


@login_required
def dashboard_home(request):
    # 后台账号（E/管理员/受限Codex）登录后进入协作测试后台
    try:
        from collab_console.access import member_profile_for

        profile = member_profile_for(request.user)
        if profile is not None and profile.is_active_member():
            return redirect("collab:dashboard")
    except ImportError:
        pass
    if role_for_user(request.user) in {
        Profile.Role.TEACHER,
        Profile.Role.ADMIN,
        Profile.Role.READONLY_TEACHER,
    }:
        return redirect("teacher-dashboard")
    return redirect("student-dashboard")


@staff_member_required
def account_manage_view(request):
    user_model = get_user_model()
    edit_id = request.GET.get("edit") or request.POST.get("account_id")
    account = get_object_or_404(user_model, pk=edit_id) if edit_id else None
    if request.method == "POST":
        form = AccountManagementForm(request.POST, user_instance=account)
        if form.is_valid():
            saved = form.save()
            # SC-01b：账号修改成功记一条操作日志。
            from dashboard.admin_audit import log_admin_action

            role_value = (
                Profile.objects.filter(user=saved).values_list("role", flat=True).first() or ""
            )
            log_admin_action(
                operator=request.user,
                action="account_change",
                target_label=f"账号：{saved.username}",
                reason="",
                detail={
                    "role": role_value,
                    "is_active": saved.is_active,
                    "password_changed": bool(request.POST.get("password1")),
                },
                request=request,
            )
            return redirect("account-manage")
    else:
        form = AccountManagementForm(user_instance=account)
    accounts = user_model.objects.select_related("profile").order_by("username")
    return render(
        request,
        "accounts/account_manage.html",
        {"form": form, "accounts": accounts, "editing_account": account},
    )
