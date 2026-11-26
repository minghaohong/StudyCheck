# -*- coding: utf-8 -*-
"""M5 SC-04b：telemetry 路由（只做加法，不动现有路由）。"""

from django.urls import path

from . import views

urlpatterns = [
    path("api/telemetry/events/", views.post_events, name="telemetry-events"),
    path("api/telemetry/log-packages/", views.upload_log_package, name="telemetry-log-package-upload"),
    path(
        "api/telemetry/log-packages/<str:package_id>/",
        views.download_log_package,
        name="telemetry-log-package-download",
    ),
]
