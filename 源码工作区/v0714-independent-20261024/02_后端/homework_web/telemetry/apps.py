# -*- coding: utf-8 -*-
"""M5 SC-04b 错误回传服务端（与廖一涵 L3 同一套接口）。

只负责接收侧：存储、指纹聚合、限流、日志包权限与 90 天保留清理。
客户端上报（断网攒包、重发、崩溃捕捉）归廖一涵 L3/L2；聚合视图与
看板归黄恩琪 H2/H3；本 app 不做那两头。

上报不带学生姓名/学校，统一 ``student_id``（任务书 §四决策 1）。
"""

from django.apps import AppConfig


class TelemetryConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "telemetry"
    verbose_name = "客户端错误回传"
