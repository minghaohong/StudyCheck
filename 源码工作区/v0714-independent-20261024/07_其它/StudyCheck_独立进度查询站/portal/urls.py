from django.urls import path
from . import views

urlpatterns = [
    path("", views.dashboard, name="dashboard"),
    path("health/", views.health, name="health"),
    path("api/login", views.api_login, name="api_login"),
    path("api/me", views.api_me, name="api_me"),
]
