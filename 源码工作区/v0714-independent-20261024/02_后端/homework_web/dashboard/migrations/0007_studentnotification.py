from django.conf import settings
from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):
    dependencies = [
        ("dashboard", "0006_assignment_priority"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.CreateModel(
            name="StudentNotification",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("notification_id", models.CharField(max_length=48, unique=True, verbose_name="通知编号")),
                ("dedupe_key", models.CharField(max_length=64, unique=True, verbose_name="防重复标识")),
                ("target_school_name", models.CharField(max_length=120, verbose_name="目标学校")),
                ("target_student_name", models.CharField(max_length=80, verbose_name="目标学生")),
                ("assignment_key", models.CharField(max_length=256, verbose_name="作业标识")),
                ("assignment_name", models.CharField(max_length=160, verbose_name="作业名称")),
                ("message", models.TextField(verbose_name="提醒内容")),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("delivered_at", models.DateTimeField(blank=True, null=True)),
                ("read_at", models.DateTimeField(blank=True, null=True)),
                ("created_by", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="student_notifications", to=settings.AUTH_USER_MODEL)),
            ],
            options={"ordering": ("-created_at", "-id")},
        ),
        migrations.AddIndex(
            model_name="studentnotification",
            index=models.Index(fields=["target_school_name", "target_student_name", "read_at"], name="student_notice_target_idx"),
        ),
    ]
