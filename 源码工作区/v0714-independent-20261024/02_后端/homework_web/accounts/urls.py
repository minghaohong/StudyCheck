from django.contrib.auth import views as auth_views
from django.urls import path

from .forms import PortalAuthenticationForm
from . import views
from . import device_token_views

urlpatterns = [
    path("", views.dashboard_home, name="dashboard-home"),
    path(
        "login/",
        views.RoleAwareLoginView.as_view(
            template_name="registration/login.html",
            authentication_form=PortalAuthenticationForm,
            redirect_authenticated_user=True,
        ),
        name="login",
    ),
    path("logout/", auth_views.LogoutView.as_view(), name="logout"),
    path("register/", views.register_view, name="register"),
    path("accounts/manage/", views.account_manage_view, name="account-manage"),
    # M6(SC-05): 设备令牌（签发 / 核验 / 撤销 / 统计）
    path("api/auth/device-tokens/", device_token_views.issue_device_token, name="device-token-issue"),
    path("api/auth/device-tokens/verify/", device_token_views.verify_device_token, name="device-token-verify"),
    path("api/auth/device-tokens/list/", device_token_views.list_device_tokens, name="device-token-list"),
    path("api/auth/device-tokens/<int:token_id>/revoke/", device_token_views.revoke_device_token, name="device-token-revoke"),
    path("api/auth/token-stats/", device_token_views.token_stats, name="device-token-stats"),
]
