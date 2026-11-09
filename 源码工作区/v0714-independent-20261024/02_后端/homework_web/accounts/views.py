from django.contrib.auth import login
from django.contrib.auth.decorators import login_required
from django.contrib.admin.views.decorators import staff_member_required
from django.contrib.auth import get_user_model
from django.contrib.auth.views import LoginView
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.csrf import csrf_failure as default_csrf_failure

from .forms import AccountManagementForm, StudentRegistrationForm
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

        if role_for_user(self.request.user) in {Profile.Role.TEACHER, Profile.Role.ADMIN}:
            return reverse("teacher-dashboard")
        return reverse("student-dashboard")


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
    if role_for_user(request.user) in {Profile.Role.TEACHER, Profile.Role.ADMIN}:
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
            form.save()
            return redirect("account-manage")
    else:
        form = AccountManagementForm(user_instance=account)
    accounts = user_model.objects.select_related("profile").order_by("username")
    return render(
        request,
        "accounts/account_manage.html",
        {"form": form, "accounts": accounts, "editing_account": account},
    )
