# -*- coding: utf-8 -*-
"""M5 SC-04b：telemetry 路由（只做加法，不动现有路由）。"""

from django.urls import path

from . import feedback_views, views

urlpatterns = [
    path("api/telemetry/events/", views.post_events, name="telemetry-events"),
    path("api/telemetry/log-packages/", views.upload_log_package, name="telemetry-log-package-upload"),
    path(
        "api/telemetry/log-packages/<str:package_id>/",
        views.download_log_package,
        name="telemetry-log-package-download",
    ),
    # R2 T-A1A2：M1a 反馈端点（只加这两条，教师后台路由另走 REQ，不改 dashboard/urls.py）。
    path("api/feedback/", views.post_feedback, name="feedback-create"),
    path("api/feedback/mine/", views.my_feedback, name="feedback-mine"),
    # 主控补 REQ-A1A2-1：教师后台列表/流转接入，沿用 telemetry 已 include 的 URL 前缀。
    path("teacher/feedback/", feedback_views.feedback_list, name="feedback-list"),
    path(
        "teacher/feedback/<int:ticket_id>/transition/",
        feedback_views.feedback_transition,
        name="feedback-transition",
    ),
]
