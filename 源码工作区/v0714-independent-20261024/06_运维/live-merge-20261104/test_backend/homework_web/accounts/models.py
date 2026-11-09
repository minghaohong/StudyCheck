from django.conf import settings
from django.db import models
from django.db.models import Q


class Profile(models.Model):
    class Role(models.TextChoices):
        STUDENT = "student", "学生"
        TEACHER = "teacher", "教师"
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
