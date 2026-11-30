# R2 T-A1A2：telemetry 合一（手工落迁移，避免 makemigrations 在沙箱中被拦截）
# 依赖 0001_initial；只增字段与模型，不改既有表语义。

from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):

    dependencies = [
        ("telemetry", "0001_initial"),
    ]

    operations = [
        migrations.AddField(
            model_name="clientevent",
            name="correlation_id",
            field=models.CharField(
                blank=True,
                db_index=True,
                default="",
                max_length=64,
                verbose_name="关联 ID",
            ),
        ),
        migrations.CreateModel(
            name="FeedbackTicket",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("student_id", models.CharField(blank=True, db_index=True, default="", max_length=64, verbose_name="匿名学生标识")),
                ("category", models.CharField(choices=[("video_playback", "video_playback"), ("download", "download"), ("ai_check", "ai_check"), ("submission", "submission"), ("login_sync", "login_sync"), ("ui_display", "ui_display"), ("performance", "performance"), ("other", "other")], max_length=32, verbose_name="分类")),
                ("content", models.TextField(blank=True, default="", verbose_name="反馈内容")),
                ("context", models.JSONField(default=dict, verbose_name="上下文")),
                ("correlation_id", models.CharField(blank=True, db_index=True, default="", max_length=64, verbose_name="关联 ID")),
                ("status", models.CharField(choices=[("pending", "待处理"), ("accepted", "已受理"), ("fixed", "已修复"), ("replied", "已回复"), ("closed", "关闭")], db_index=True, default="pending", max_length=16, verbose_name="状态")),
                ("created_at", models.DateTimeField(auto_now_add=True, db_index=True, verbose_name="创建时间")),
                ("updated_at", models.DateTimeField(auto_now=True, verbose_name="更新时间")),
            ],
            options={
                "verbose_name": "反馈工单",
                "verbose_name_plural": "反馈工单",
                "ordering": ["-created_at"],
            },
        ),
        migrations.CreateModel(
            name="FeedbackStatusLog",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("from_status", models.CharField(blank=True, default="", max_length=16, verbose_name="原状态")),
                ("to_status", models.CharField(max_length=16, verbose_name="新状态")),
                ("operator", models.CharField(blank=True, default="", max_length=80, verbose_name="操作人")),
                ("changed_at", models.DateTimeField(auto_now_add=True, verbose_name="变更时间")),
                ("ticket", models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name="status_logs", to="telemetry.feedbackticket", verbose_name="工单")),
            ],
            options={
                "verbose_name": "工单状态流转",
                "verbose_name_plural": "工单状态流转",
                "ordering": ["-changed_at"],
            },
        ),
    ]
