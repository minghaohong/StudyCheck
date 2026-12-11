from django.conf import settings
from django.db import models
import hashlib
import secrets
import string
from datetime import timedelta

from django.db.models import Q
from django.utils import timezone


class Profile(models.Model):
    class Role(models.TextChoices):
        STUDENT = "student", "学生"
        TEACHER = "teacher", "教师"
        READONLY_TEACHER = "readonly_teacher", "只读教师"
        ADMIN = "admin", "管理员"

    user = models.OneToOneField(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="profile",
        verbose_name="账号",
    )
    role = models.CharField("角色", max_length=16, choices=Role.choices, default=Role.STUDENT)
    school_name = models.CharField("学校", max_length=120, blank=True)
    student_name = models.CharField("学生姓名", max_length=80, blank=True)

    class Meta:
        verbose_name = "身份资料"
        verbose_name_plural = "身份资料"
        constraints = [
            models.UniqueConstraint(
                fields=("school_name", "student_name"),
                condition=~Q(school_name="") & ~Q(student_name=""),
                name="unique_claimed_student_identity",
            )
        ]

    def __str__(self):
        display_name = self.student_name or self.user.get_username()
        return f"{display_name}（{self.get_role_display()}）"

    def save(self, *args, **kwargs):
        self.school_name = self.school_name.strip()
        self.student_name = self.student_name.strip()
        super().save(*args, **kwargs)


def role_for_user(user) -> str:
    if user.is_superuser or user.is_staff:
        return Profile.Role.ADMIN
    profile, _ = Profile.objects.get_or_create(user=user)
    return profile.role


def is_readonly_teacher(user) -> bool:
    """是否为只读教师：非 staff、非 superuser，且 Profile.role 为只读教师。"""
    if user is None or not getattr(user, "is_authenticated", False):
        return False
    if user.is_superuser or user.is_staff:
        return False
    profile, _ = Profile.objects.get_or_create(user=user)
    return profile.role == Profile.Role.READONLY_TEACHER


# ---------------------------------------------------------------------------
# M6(SC-05): 学生 + 设备绑定令牌（2026-11-26，第二轮）。
# 旧共享令牌（api_token / admin_token / legacy_api_token）一律不动（冻结令）：
# 设备令牌是新增的第二条认证路，只做加法；过渡期内两者并存。
# 令牌原文只在签发时返回一次，库里只存 SHA-256 摘要。
# ---------------------------------------------------------------------------

_CODE_ALPHABET = "ABCDEFGHJKMNPQRSTUVWXYZ23456789"  # 去掉易混淆的 0/O/1/I/L


class DeviceToken(models.Model):
    """与「学生 + 设备」绑定的可撤销令牌。"""

    class AuthMode(models.TextChoices):
        PASSWORD = "password", "账号密码"
        ACTIVATION_CODE = "activation_code", "一次性激活码"

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="device_tokens",
        verbose_name="账号",
    )
    device_id = models.CharField(
        "设备标识", max_length=128, help_text="客户端生成的设备 UUID，首次激活时上报"
    )
    device_label = models.CharField("设备备注", max_length=120, blank=True)
    token_hash = models.CharField(
        "令牌摘要", max_length=64, unique=True, help_text="只存 SHA-256 摘要，原文只在签发时返回一次"
    )
    auth_mode = models.CharField(
        "签发方式", max_length=16, choices=AuthMode.choices, default=AuthMode.PASSWORD
    )
    created_at = models.DateTimeField("签发时间", auto_now_add=True)
    last_used_at = models.DateTimeField("最后使用", null=True, blank=True)
    revoked_at = models.DateTimeField("撤销时间", null=True, blank=True)

    class Meta:
        verbose_name = "设备令牌"
        verbose_name_plural = "设备令牌"
        indexes = [
            models.Index(fields=("user", "device_id"), name="dt_user_device_idx"),
        ]
        ordering = ("-created_at",)

    def __str__(self):
        return f"{self.user} / {self.device_id[:12]}"

    @property
    def is_active(self) -> bool:
        return self.revoked_at is None

    @staticmethod
    def hash_token(raw_token: str) -> str:
        return hashlib.sha256(str(raw_token or "").encode("utf-8")).hexdigest()

    @classmethod
    def issue(cls, *, user, device_id, auth_mode, device_label=""):
        """签发新令牌；同一设备上旧的有效令牌同时撤销（一台设备同时只认一个令牌）。"""
        raw = secrets.token_urlsafe(32)
        cls.objects.filter(
            user=user, device_id=device_id, revoked_at__isnull=True
        ).update(revoked_at=timezone.now())
        instance = cls.objects.create(
            user=user,
            device_id=device_id,
            device_label=device_label,
            token_hash=cls.hash_token(raw),
            auth_mode=auth_mode,
        )
        return instance, raw

    def mark_used(self) -> None:
        self.last_used_at = timezone.now()
        self.save(update_fields=("last_used_at",))

    def revoke(self) -> None:
        if self.revoked_at is None:
            self.revoked_at = timezone.now()
            self.save(update_fields=("revoked_at",))


class ActivationCode(models.Model):
    """一次性激活码：老师/管理员发给学生，学生首登时凭码领设备令牌。"""

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="activation_codes",
        verbose_name="账号",
    )
    code_hash = models.CharField("激活码摘要", max_length=64, unique=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="created_activation_codes",
        verbose_name="发放人",
    )
    created_at = models.DateTimeField("发放时间", auto_now_add=True)
    expires_at = models.DateTimeField("过期时间")
    used_at = models.DateTimeField("使用时间", null=True, blank=True)

    class Meta:
        verbose_name = "一次性激活码"
        verbose_name_plural = "一次性激活码"
        ordering = ("-created_at",)

    def __str__(self):
        return f"{self.user} / {self.created_at:%Y-%m-%d}"

    @staticmethod
    def hash_code(raw_code: str) -> str:
        return hashlib.sha256(str(raw_code or "").encode("utf-8")).hexdigest()

    @classmethod
    def create_code(cls, *, user, created_by=None, ttl_hours=72):
        """生成一个 10 位激活码；原文只返回一次，调用方负责当面/私下交给学生。"""
        raw = "".join(secrets.choice(_CODE_ALPHABET) for _ in range(10))
        instance = cls.objects.create(
            user=user,
            code_hash=cls.hash_code(raw),
            created_by=created_by,
            expires_at=timezone.now() + timedelta(hours=ttl_hours),
        )
        return instance, raw

    def is_usable(self) -> bool:
        return self.used_at is None and timezone.now() < self.expires_at

    def mark_used(self) -> None:
        self.used_at = timezone.now()
        self.save(update_fields=("used_at",))


class LoginFailure(models.Model):
    """一次登录失败记录（SC-01b，django-axes 等效实现）。

    只存账号 + IP + 时间，不存密码。连续 5 次失败（同账号同 IP、15 分钟内）
    即锁定，成功登录清零；锁定期间的失败不重复记，锁定期不无限延长。
    """

    username = models.CharField("账号", max_length=150, db_index=True)
    ip_address = models.GenericIPAddressField("来源 IP", null=True, blank=True)
    attempted_at = models.DateTimeField("失败时间", auto_now_add=True)

    class Meta:
        ordering = ("-attempted_at", "-id")
        verbose_name = "登录失败记录"
        verbose_name_plural = "登录失败记录"
        indexes = [
            models.Index(fields=("username", "ip_address", "attempted_at"), name="login_fail_user_ip_idx"),
        ]

    def __str__(self):
        return f"{self.username} · {self.ip_address or '-'} · {self.attempted_at:%Y-%m-%d %H:%M}"
