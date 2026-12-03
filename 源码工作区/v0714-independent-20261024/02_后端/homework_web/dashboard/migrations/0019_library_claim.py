# -*- coding: utf-8 -*-
"""学习库两张新表：LibraryItem + ClaimRecord（0.14.0 Phase 1）。

只含两张新表、零 AlterField、零 DeleteModel；现有 0018 个迁移文件一个不动。
字段与 ``dashboard/models.py`` 的 LibraryItem / ClaimRecord 一一对应
（Django 字段名不带 ``_id`` 后缀，落库列名即设计文档的
``source_md_id`` / ``library_item_id`` / ``assignment_id``）。
"""
from django.conf import settings
from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):

    dependencies = [
        ("dashboard", "0018_teacherfeedback_rubric_scores"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.CreateModel(
            name="LibraryItem",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("library_item_id", models.CharField(max_length=32, unique=True, verbose_name="条目编码")),
                ("source_md", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="library_items", to="dashboard.markdownlibraryitem", verbose_name="来源 MD")),
                ("title", models.CharField(max_length=160, verbose_name="展示标题")),
                ("course_key", models.CharField(max_length=120, unique=True, verbose_name="课程包标识")),
                ("episode_count", models.PositiveIntegerField(default=0, verbose_name="集数/卡数")),
                ("estimated_hours", models.FloatField(default=0, verbose_name="预计时长（小时）")),
                ("difficulty", models.CharField(choices=[("A", "A 档"), ("B", "B 档"), ("C", "C 档"), ("未分档", "未分档")], default="未分档", max_length=8, verbose_name="难度")),
                ("audience_text", models.TextField(blank=True, verbose_name="适用人群")),
                ("defense_note", models.TextField(blank=True, verbose_name="答辩说明")),
                ("default_days", models.PositiveSmallIntegerField(choices=[(7, "7 天"), (14, "14 天"), (21, "21 天"), (28, "28 天")], default=14, verbose_name="默认期限（天）")),
                ("fixed_deadline", models.DateTimeField(blank=True, null=True, verbose_name="固定截止")),
                ("max_active_claims", models.PositiveSmallIntegerField(default=3, verbose_name="同时可领上限")),
                ("visibility_school", models.CharField(blank=True, max_length=120, verbose_name="可见学校")),
                ("visibility_groups", models.CharField(blank=True, max_length=240, verbose_name="可见分组")),
                ("status", models.CharField(choices=[("listed", "上架"), ("delisted", "下架")], default="delisted", max_length=16, verbose_name="状态")),
                ("published_by", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name="published_library_items", to=settings.AUTH_USER_MODEL, verbose_name="上架人")),
                ("published_at", models.DateTimeField(blank=True, null=True, verbose_name="上架时间")),
            ],
            options={"ordering": ("course_key",), "verbose_name": "学习库条目", "verbose_name_plural": "学习库条目"},
        ),
        migrations.CreateModel(
            name="ClaimRecord",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("claim_id", models.CharField(max_length=32, unique=True, verbose_name="认领编码")),
                ("student_id", models.CharField(max_length=128, verbose_name="学生标识")),
                ("school_name", models.CharField(max_length=120, verbose_name="学校")),
                ("library_item", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="claims", to="dashboard.libraryitem", verbose_name="认领条目")),
                ("assignment", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="claims", to="dashboard.assignment", verbose_name="认领建的作业")),
                ("status", models.CharField(choices=[("active", "进行中"), ("completed", "已完成"), ("overdue", "已逾期"), ("withdrawn", "已退回"), ("abandoned", "已放弃"), ("extended", "已延期")], default="active", max_length=16, verbose_name="状态")),
                ("start_at", models.DateTimeField(verbose_name="开始时间")),
                ("deadline_at", models.DateTimeField(verbose_name="截止时间")),
                ("claimed_at", models.DateTimeField(auto_now_add=True, verbose_name="认领时刻")),
                ("defense_partner", models.CharField(blank=True, max_length=80, verbose_name="答辩同学")),
                ("withdrawn_at", models.DateTimeField(blank=True, null=True, verbose_name="退回时刻")),
                ("withdraw_reason", models.TextField(blank=True, verbose_name="退回原因")),
                ("extended_times", models.PositiveSmallIntegerField(default=0, verbose_name="延期次数")),
                ("progress_snapshot", models.JSONField(blank=True, null=True, verbose_name="进度快照")),
            ],
            options={
                "ordering": ("-claimed_at", "-id"),
                "verbose_name": "认领记录",
                "verbose_name_plural": "认领记录",
                "constraints": [
                    models.UniqueConstraint(
                        condition=models.Q(("status__in", ["active", "extended"])),
                        fields=("student_id", "school_name", "library_item"),
                        name="unique_active_claim_per_student_item",
                    )
                ],
            },
        ),
    ]
