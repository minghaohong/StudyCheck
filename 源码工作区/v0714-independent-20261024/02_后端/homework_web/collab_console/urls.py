from django.contrib.auth import views as auth_views
from django.urls import path
from django.views.generic import RedirectView

from . import views
from .codex_api import codex_api
from accounts.forms import PortalAuthenticationForm

app_name = "collab"

urlpatterns = [
    path("", RedirectView.as_view(pattern_name="collab:login", permanent=False), name="home"),
    path(
        "login/",
        auth_views.LoginView.as_view(
            template_name="collab_console/login.html",
            authentication_form=PortalAuthenticationForm,
            redirect_authenticated_user=True,
            next_page="collab:dashboard",
        ),
        name="login",
    ),
    path("logout/", auth_views.LogoutView.as_view(next_page="collab:login"), name="logout"),
    path("dashboard/", views.dashboard, name="dashboard"),
    path("submissions/", views.submissions, name="submissions"),
    path("submissions/<str:submission_id>/", views.submission_detail, name="submission-detail"),
    path("tasks/", views.tasks, name="tasks"),
    path("audit/", views.audit, name="audit"),
    path("accounts/", views.accounts, name="accounts"),
    path("change-password/", views.change_password, name="change-password"),
    path("api/v1/<str:tool>/", codex_api, name="codex-api"),
]
