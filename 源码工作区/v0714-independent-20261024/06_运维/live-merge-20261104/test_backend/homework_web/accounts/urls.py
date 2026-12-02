from django.contrib.auth import views as auth_views
from django.urls import path

from .forms import PortalAuthenticationForm
from . import views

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
]
