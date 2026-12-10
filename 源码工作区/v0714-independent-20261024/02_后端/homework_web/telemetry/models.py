# -*- coding: utf-8 -*-
"""M5 SC-04b：客户端错误回传的存储模型。

R2 T-A1A2 telemetry 合一：以洪版为底座，并入廖版的 ``correlation_id``、
FeedbackTicket / FeedbackStatusLog、8 类 category 与状态流转。
不并廖版 ``migrations/0001``（迁移由主控合并后执行 makemigrations telemetry）。
"""

from django.db import models

# SC-14 学习事件类型（与客户端 services/learning_recorder.py 同步）。
LEARNING_EVENT_TYPES = frozenset(
    {
        "learning_heartbeat",
        "video_start",
        "video_end",
        "submit",
        "page_stay",
        "paste",
    }
)


class ClientEvent(models.Model):
    """客户端上报的一条事件（log / crash / video_error / SC-14 学习事件）。"""

    class EventType(models.TextChoices):
        LOG = "log", "日志"
        CRASH = "crash", "崩溃"
        VIDEO_ERROR = "video_error", "视频错误"
        # SC-14 学习事件：服务端存 ClientEvent，客户端本地另留 jsonl 审计副本。
        LEARNING_HEARTBEAT = "learning_heartbeat", "学习心跳"
        VIDEO_START = "video_start", "视频开始"
        VIDEO_END = "video_end", "视频结束"
        SUBMIT = "submit", "提交"
        PAGE_STAY = "page_stay", "页面停留"
        PASTE = "paste", "粘贴（只记发生）"

    event_type = models.CharField("事件类型", max_length=32, choices=EventType.choices, db_index=True)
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
    # R2 T-A1A2（廖版并集）：串联事件与反馈工单的关联 ID，客户端上报 uuid4().hex。
    correlation_id = models.CharField("关联 ID", max_length=64, blank=True, default="", db_index=True)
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
    event_type = models.CharField("事件类型", max_length=32, choices=ClientEvent.EventType.choices)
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


# ---------------------------------------------------------------------------
# R2 T-A1A2：廖版 M1a 反馈工单并集（状态流转 + 8 类封闭枚举）。
# ---------------------------------------------------------------------------


class FeedbackStatus(models.TextChoices):
    """工单状态：pending → accepted → fixed → replied → closed（closed 为终态）。"""

    PENDING = "pending", "待处理"
    ACCEPTED = "accepted", "已受理"
    FIXED = "fixed", "已修复"
    REPLIED = "replied", "已回复"
    CLOSED = "closed", "关闭"


# 8 类封闭枚举（已拍板，v1 不新增；非法 category 由视图返回 400，不 fallback）。
FEEDBACK_CATEGORIES = (
    "video_playback",  # 视频播放
    "download",  # 下载
    "ai_check",  # AI 自查
    "submission",  # 作业提交
    "login_sync",  # 登录/云端同步
    "ui_display",  # 界面显示
    "performance",  # 卡顿/性能
    "other",  # 其他
)
CATEGORY_CHOICES = tuple((c, c) for c in FEEDBACK_CATEGORIES)


class FeedbackTicket(models.Model):
    """M1a 反馈工单。student_id 可空；定位信息由客户端写入 context，不新增姓名/学校字段。"""

    student_id = models.CharField("匿名学生标识", max_length=64, blank=True, default="", db_index=True)
    category = models.CharField("分类", max_length=32, choices=CATEGORY_CHOICES)
    content = models.TextField("反馈内容", blank=True, default="")
    # 错误日志反馈（2026-12-06）：教师的处理回复，学生经 my_feedback 看到。
    reply = models.TextField("处理回复", blank=True, default="")
    context = models.JSONField("上下文", default=dict)
    correlation_id = models.CharField("关联 ID", max_length=64, blank=True, default="", db_index=True)
    status = models.CharField(
        "状态", max_length=16, choices=FeedbackStatus.choices, default=FeedbackStatus.PENDING, db_index=True
    )
    created_at = models.DateTimeField("创建时间", auto_now_add=True, db_index=True)
    updated_at = models.DateTimeField("更新时间", auto_now=True)

    class Meta:
        verbose_name = "反馈工单"
        verbose_name_plural = "反馈工单"
        ordering = ["-created_at"]

    def __str__(self):
        return f"FB/{self.id}/{self.category}/{self.status}"


class FeedbackStatusLog(models.Model):
    """状态流转留痕：操作人与时间。"""

    ticket = models.ForeignKey(FeedbackTicket, on_delete=models.CASCADE, related_name="status_logs", verbose_name="工单")
    from_status = models.CharField("原状态", max_length=16, blank=True, default="")
    to_status = models.CharField("新状态", max_length=16)
    operator = models.CharField("操作人", max_length=80, blank=True, default="")
    changed_at = models.DateTimeField("变更时间", auto_now_add=True)

    class Meta:
        verbose_name = "工单状态流转"
        verbose_name_plural = "工单状态流转"
        ordering = ["-changed_at"]

    def __str__(self):
        return f"FB/{self.ticket_id}: {self.from_status or '-'} -> {self.to_status}"
