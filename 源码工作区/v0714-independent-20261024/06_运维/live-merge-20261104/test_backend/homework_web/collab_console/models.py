"""协作测试后台数据模型（聚焦 E 板块测试平台，P0）。

按最新范围：成员侧保留原有姓名免密上传，不做成员个人后台；
回滚/发布由 E 受控处理。本模块服务 E 测试后台与受限 Codex 工具：
- 提交登记 / 测试报告 / 板块版本摘要（读取机制状态与投递区，只读展示）
- 测试任务（TestTask：固定动作白名单、幂等、部署锁）
- 回滚候选请求（E 创建，P2 接入执行链路）
- 审计（只追加）
- 一次性初始密码（E/admin/codex_runner 账号）
"""
from django.conf import settings
from django.db import models


class Roles:
    MEMBER = "member"
    TESTER = "tester"
    RELEASE_MANAGER = "release_manager"
    RELEASE_APPROVER = "release_approver"
    ADMIN = "admin"
    CODEX_RUNNER = "codex_runner"

    CHOICES = [
        (MEMBER, "成员"),
        (TESTER, "测试员"),
        (RELEASE_MANAGER, "发布管理员"),
        (RELEASE_APPROVER, "发布审批人"),
        (ADMIN, "管理员"),
        (CODEX_RUNNER, "受限Codex"),
    ]


ROLE_ALL = {role for role, _ in Roles.CHOICES}
MODULE_IDS = ("A", "B", "C", "D", "E", "cloud", "ops")

# 板块展示名（对齐机制 module-map.json 权威名称）
MODULE_LABELS = {
    "A": "学习任务与课程",
    "B": "视频下载与播放",
    "C": "作业生成与提交",
    "D": "AI自查与质量规则",
    "E": "桌面UI与系统",
    "cloud": "云端接收、报告与Web",
    "ops": "运维与发布",
}


class MemberProfile(models.Model):
    """E 与管理员身份：角色集合（逗号分隔）。"""

    class Status(models.TextChoices):
        ACTIVE = "active", "启用"
        DISABLED = "disabled", "停用"

    user = models.OneToOneField(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="member_profile",
        verbose_name="账号",
    )
    display_name = models.CharField("显示姓名", max_length=80, blank=True)
    roles = models.CharField(
        "角色",
        max_length=120,
        default=Roles.MEMBER,
        help_text="逗号分隔，如 member,tester,release_manager",
    )
    status = models.CharField(
        "状态", max_length=16, choices=Status.choices, default=Status.ACTIVE
    )
    must_change_password = models.BooleanField("首次登录需改密", default=True)
    created_at = models.DateTimeField("创建时间", auto_now_add=True)
    updated_at = models.DateTimeField("更新时间", auto_now=True)

    class Meta:
        verbose_name = "测试后台账号"
        verbose_name_plural = "测试后台账号"

    def __str__(self):
        return f"{self.display_name or self.user.get_username()}（{self.roles}）"

    @property
    def role_list(self) -> list[str]:
        return [r for r in (self.roles or "").split(",") if r in ROLE_ALL]

    def has_role(self, role: str) -> bool:
        return role in self.role_list

    def is_active_member(self) -> bool:
        return self.status == self.Status.ACTIVE and self.user.is_active


class SubmissionRecord(models.Model):
    """提交登记（投递区 metadata.json 的索引，不存 ZIP 内容）。"""

    submission_id = models.CharField("提交编号", max_length=64, unique=True)
    module_id = models.CharField("板块", max_length=16)
    author = models.CharField("上传人", max_length=80, blank=True)
    archive_sha256 = models.CharField("SHA-256", max_length=64, blank=True)
    original_filename = models.CharField("原始文件名", max_length=255, blank=True)
    size_bytes = models.BigIntegerField("大小（字节）", default=0)
    received_at = models.DateTimeField("接收时间")
    status = models.CharField("状态", max_length=24, default="RECEIVED")
    base_release = models.CharField("基线版本", max_length=64, blank=True)
    changed_paths = models.TextField("修改文件清单", blank=True)
    report_path = models.CharField("测试报告路径", max_length=255, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "提交登记"
        verbose_name_plural = "提交登记"
        ordering = ["-received_at"]

    def __str__(self):
        return f"{self.submission_id}（{self.module_id}）"


class TestReportLink(models.Model):
    """指向机制 events/reports 的只读测试报告。"""

    submission = models.ForeignKey(
        SubmissionRecord, on_delete=models.CASCADE, related_name="reports"
    )
    report_id = models.CharField("报告编号", max_length=64, blank=True)
    gate_result = models.CharField("门禁结果", max_length=24, blank=True)
    summary = models.TextField("摘要", blank=True)
    report_path = models.CharField("报告路径", max_length=255, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "测试报告"
        verbose_name_plural = "测试报告"

    def __str__(self):
        return f"{self.report_id}（{self.gate_result}）"


class ModuleVersionSummary(models.Model):
    """板块版本历史摘要（数据源自机制状态，可刷新）。"""

    module_id = models.CharField("板块", max_length=16)
    version = models.CharField("版本", max_length=32)
    submission = models.ForeignKey(
        SubmissionRecord,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="version_links",
    )
    status = models.CharField("状态", max_length=24, blank=True)
    published_at = models.DateTimeField("发布时间", null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "板块版本摘要"
        verbose_name_plural = "板块版本摘要"
        constraints = [
            models.UniqueConstraint(
                fields=("module_id", "version"), name="unique_module_version"
            )
        ]

    def __str__(self):
        return f"{self.module_id} {self.version}"


class TestTask(models.Model):
    """测试任务：固定动作白名单 + 幂等 + 部署锁（P1 完整执行，P0 建模型）。"""

    class Status(models.TextChoices):
        QUEUED = "queued", "排队中"
        RUNNING = "running", "执行中"
        SUCCEEDED = "succeeded", "成功"
        FAILED = "failed", "失败"
        CANCELLED = "cancelled", "已取消"

    task_id = models.CharField("任务ID", max_length=64, unique=True)
    action = models.CharField("动作", max_length=64)
    event_id = models.CharField("事件/提交编号", max_length=64, blank=True)
    requested_by = models.CharField("发起人", max_length=80, blank=True)
    idempotency_key = models.CharField("幂等键", max_length=128, blank=True)
    status = models.CharField(
        "状态", max_length=16, choices=Status.choices, default=Status.QUEUED
    )
    payload = models.TextField("任务参数JSON", blank=True)
    result_summary = models.TextField("结果摘要", blank=True)
    locked_at = models.DateTimeField("锁时间", null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "测试任务"
        verbose_name_plural = "测试任务"
        ordering = ["-created_at"]

    def __str__(self):
        return f"{self.task_id}（{self.action}）"


class RollbackRequest(models.Model):
    """回滚候选请求（E 创建；执行链路 P2 接入）。"""

    module_id = models.CharField("板块", max_length=16)
    target_version = models.CharField("目标版本", max_length=32)
    source_version = models.CharField("当前版本", max_length=32, blank=True)
    requester = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="rollback_requests"
    )
    status = models.CharField("状态", max_length=24, default="DRAFT")
    note = models.TextField("备注", blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "回滚候选请求"
        verbose_name_plural = "回滚候选请求"

    def __str__(self):
        return f"{self.module_id} → {self.target_version}（{self.status}）"


class AuditEvent(models.Model):
    """全部写操作审计（只追加，不可编辑/删除）。"""

    actor = models.CharField("操作人", max_length=80)
    actor_role = models.CharField("角色", max_length=64, blank=True)
    action = models.CharField("动作", max_length=64)
    target = models.CharField("目标", max_length=128, blank=True)
    request_time = models.DateTimeField("请求时间")
    before_state = models.CharField("操作前状态", max_length=128, blank=True)
    after_state = models.CharField("操作后状态", max_length=128, blank=True)
    result = models.CharField("结果", max_length=24, blank=True)
    ip = models.CharField("来源IP", max_length=64, blank=True)
    note = models.TextField("说明", blank=True)

    class Meta:
        verbose_name = "审计记录"
        verbose_name_plural = "审计记录"
        ordering = ["-request_time"]

    def __str__(self):
        return f"{self.actor} {self.action} {self.target}"


class OneTimePassword(models.Model):
    """一次性初始密码（只存哈希，明文仅交付一次）。"""

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="otps"
    )
    token_hash = models.CharField("密码哈希", max_length=128)
    expires_at = models.DateTimeField("过期时间")
    used_at = models.DateTimeField("使用时间", null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "一次性密码"
        verbose_name_plural = "一次性密码"

    def __str__(self):
        return f"OTP {self.user.get_username()}"


class CodexRunnerToken(models.Model):
    """受限 Codex 工具凭证（只存 SHA-256，明文仅交付一次，可停用）。"""

    name = models.CharField("凭证名", max_length=80, unique=True)
    token_hash = models.CharField("Token哈希", max_length=64, unique=True)
    active = models.BooleanField("启用", default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    last_used_at = models.DateTimeField("最后使用", null=True, blank=True)

    class Meta:
        verbose_name = "受限Codex凭证"
        verbose_name_plural = "受限Codex凭证"

    def __str__(self):
        return f"token:{self.name}（{'启用' if self.active else '停用'}）"
