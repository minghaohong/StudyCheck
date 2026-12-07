# -*- coding: utf-8 -*-
"""摄像头监测两张新表：WatchEvidenceAuditLog 与 WatchExemption（0.15.0 C 轨）。

只含两张新表、零 AlterField、零 DeleteModel；现有 0025 个迁移文件一个不动。
证据照片的索引行不在 Django 库里（在 receiver 的 watch_evidence.db），
本迁移只建审计与豁免表。迁移号 0026（落盘号）。
"""
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("dashboard", "0025_reminder_dismissal"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.CreateModel(
            name="WatchEvidenceAuditLog",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("action", models.CharField(choices=[("view", "查看照片"), ("exempt", "豁免学生"), ("unexempt", "取消豁免"), ("settings", "修改监测开关")], max_length=16, verbose_name="动作")),
                ("student_id", models.CharField(db_index=True, max_length=128, verbose_name="被查看/被豁免的学生标识")),
                ("session_id", models.CharField(blank=True, max_length=128, verbose_name="学习会话")),
                ("evidence_id", models.IntegerField(blank=True, null=True, verbose_name="证据行 id")),
                ("detail", models.CharField(blank=True, max_length=240, verbose_name="说明")),
                ("created_at", models.DateTimeField(auto_now_add=True, verbose_name="操作时间")),
                ("actor", models.ForeignKey(blank=True, null=True, on_delete=models.SET_NULL, related_name="watch_audit_logs", to=settings.AUTH_USER_MODEL, verbose_name="操作人")),
            ],
            options={
                "ordering": ("-created_at", "-id"),
                "verbose_name": "摄像头监测审计记录",
                "verbose_name_plural": "摄像头监测审计记录",
            },
        ),
        migrations.CreateModel(
            name="WatchExemption",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("student_id", models.CharField(db_index=True, max_length=128, verbose_name="学生标识")),
                ("school_name", models.CharField(blank=True, max_length=120, verbose_name="学校")),
                ("reason", models.CharField(max_length=240, verbose_name="豁免原因")),
                ("active", models.BooleanField(default=True, verbose_name="生效中")),
                ("created_at", models.DateTimeField(auto_now_add=True, verbose_name="创建时间")),
                ("updated_at", models.DateTimeField(auto_now=True, verbose_name="最后修改时间")),
                ("created_by", models.ForeignKey(blank=True, null=True, on_delete=models.SET_NULL, related_name="watch_exemptions", to=settings.AUTH_USER_MODEL, verbose_name="操作人")),
            ],
            options={
                "ordering": ("-updated_at", "-id"),
                "verbose_name": "摄像头监测豁免",
                "verbose_name_plural": "摄像头监测豁免",
                "constraints": [
                    models.UniqueConstraint(fields=("student_id",), name="unique_watch_exemption_student")
                ],
            },
        ),
    ]
