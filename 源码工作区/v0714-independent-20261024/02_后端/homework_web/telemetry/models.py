# -*- coding: utf-8 -*-
"""M5 SC-04b：客户端错误回传的存储模型。"""

from django.db import models


class ClientEvent(models.Model):
    """客户端上报的一条事件（log / crash / video_error）。"""

    class EventType(models.TextChoices):
        LOG = "log", "日志"
        CRASH = "crash", "崩溃"
        VIDEO_ERROR = "video_error", "视频错误"

    event_type = models.CharField("事件类型", max_length=16, choices=EventType.choices, db_index=True)
    # 只存 student_id，不存姓名/学校（任务书 §四决策 1）。
    student_id = models.CharField("学生 ID", max_length=64, blank=True, default="")
    # 匿名机器标识（廖一涵 6 问第 3 问未定前，先以客户端上报的 machine_id 为准）。
    machine_id = models.CharField("机器 ID", max_length=128, blank=True, default="", db_index=True)
    assignment_id = models.CharField("作业 ID", max_length=128, blank=True, default="")
    app_version = models.CharField("客户端版本", max_length=32, blank=True, default="")
    payload = models.JSONField("事件内容", default=dict)
    # 客户端提供的幂等键；同一键重发只留 1 条。客户端不提供时服务端
    # 每条生成随机键（不拿指纹当幂等键，否则同一异常报 10 次会被压成 1 条）。
    dedup_key = models.CharField("幂等键", max_length=128, unique=True, null=True, blank=True)
    fingerprint = models.CharField("指纹", max_length=40, db_index=True)
    client_event_at = models.DateTimeField("客户端事件时间", null=True, blank=True)
    created_at = models.DateTimeField("服务端接收时间", auto_now_add=True, db_index=True)

    class Meta:
        verbose_name = "客户端事件"
        verbose_name_plural = "客户端事件"
        indexes = [
            models.Index(fields=["machine_id", "created_at"]),
            models.Index(fields=["fingerprint", "created_at"]),
        ]

    def __str__(self):
        return f"{self.event_type}:{self.fingerprint[:8]}@{self.created_at:%Y-%m-%d %H:%M}"


class EventFingerprint(models.Model):
    """指纹聚合：一行 = 同一异常（同指纹）的全部上报。"""

    fingerprint = models.CharField("指纹", max_length=40, primary_key=True)
    event_type = models.CharField("事件类型", max_length=16, choices=ClientEvent.EventType.choices)
    count = models.PositiveIntegerField("上报次数", default=0)
    first_seen = models.DateTimeField("首次出现", auto_now_add=True)
    last_seen = models.DateTimeField("最近出现", auto_now=True)
    sample_payload = models.JSONField("最新一条样本内容", default=dict)

    class Meta:
        verbose_name = "事件指纹聚合"
        verbose_name_plural = "事件指纹聚合"

    def __str__(self):
        return f"{self.event_type}:{self.fingerprint[:8]} x{self.count}"


class LogPackage(models.Model):
    """客户端上传的日志包（zip，≤5MB），编号 FB-日期-序号。"""

    package_id = models.CharField("日志包编号", max_length=32, unique=True)
    filename = models.CharField("原始文件名", max_length=255)
    size_bytes = models.PositiveIntegerField("大小（字节）")
    sha256 = models.CharField("SHA-256", max_length=64)
    storage_path = models.CharField("服务端存储路径", max_length=512)
    machine_id = models.CharField("机器 ID", max_length=128, blank=True, default="")
    student_id = models.CharField("学生 ID", max_length=64, blank=True, default="")
    created_at = models.DateTimeField("上传时间", auto_now_add=True, db_index=True)

    class Meta:
        verbose_name = "日志包"
        verbose_name_plural = "日志包"

    def __str__(self):
        return self.package_id
