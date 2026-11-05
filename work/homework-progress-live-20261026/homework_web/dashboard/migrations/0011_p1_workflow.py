# -*- coding: utf-8 -*-
"""v0.7.0（P1）：发布范围细化、版本变更摘要、通知范围、补做次数追踪。"""

import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("dashboard", "0010_teacherfeedback_redo"),
        ("accounts", "0001_initial"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        # ---- 作业发布范围：分组 / 个别学生 / 排除名单 ----
        migrations.AddField(
            model_name="assignment",
            name="target_students",
            field=models.ManyToManyField(
                blank=True,
                related_name="targeted_assignments",
                to="accounts.profile",
                verbose_name="指定学生",
            ),
        ),
        migrations.AddField(
            model_name="assignment",
            name="excluded_students",
            field=models.ManyToManyField(
                blank=True,
                related_name="excluded_assignments",
                to="accounts.profile",
                verbose_name="排除学生",
            ),
        ),
        migrations.AddField(
            model_name="assignment",
            name="publish_scope",
            field=models.JSONField(blank=True, default=dict, verbose_name="发布范围快照"),
        ),
        # ---- 作业版本历史：变更摘要 ----
        migrations.AddField(
            model_name="assignmentversion",
            name="change_summary",
            field=models.JSONField(blank=True, default=list, verbose_name="变更摘要"),
        ),
        migrations.AddField(
            model_name="assignmentversion",
            name="change_reason",
            field=models.CharField(
                blank=True, max_length=240, verbose_name="修订说明"
            ),
        ),
        # ---- 通知中心：发送范围 ----
        migrations.AddField(
            model_name="studentnotification",
            name="audience",
            field=models.CharField(
                choices=[
                    ("single", "单个学生"),
                    ("selected", "勾选学生"),
                    ("group", "按分组"),
                    ("school", "全校"),
                    ("all", "全体"),
                    ("missing", "未完成学生"),
                ],
                default="single",
                max_length=16,
                verbose_name="发送范围",
            ),
        ),
        migrations.AddField(
            model_name="studentnotification",
            name="group_ids",
            field=models.JSONField(blank=True, default=list, verbose_name="目标分组"),
        ),
        # ---- 补做次数追踪 ----
        migrations.CreateModel(
            name="RedoAttempt",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("student_ref", models.CharField(blank=True, max_length=128, verbose_name="学生标识")),
                ("school_name", models.CharField(blank=True, max_length=120, verbose_name="学校")),
                ("student_name", models.CharField(blank=True, max_length=80, verbose_name="学生")),
                ("assignment_key", models.CharField(blank=True, max_length=256, verbose_name="作业标识")),
                ("learning_day_key", models.CharField(blank=True, max_length=64, verbose_name="学习日")),
                ("attempt_no", models.PositiveSmallIntegerField(verbose_name="第几次补做")),
                ("submission_id", models.CharField(blank=True, max_length=128, verbose_name="补做提交编号")),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                (
                    "feedback",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="redo_attempts",
                        to="dashboard.teacherfeedback",
                        verbose_name="退回记录",
                    ),
                ),
                (
                    "student",
                    models.ForeignKey(
                        blank=True,
                        null=True,
                        on_delete=django.db.models.deletion.SET_NULL,
                        related_name="redo_attempts",
                        to="accounts.profile",
                        verbose_name="学生",
                    ),
                ),
            ],
            options={"ordering": ("-created_at", "-id")},
        ),
        migrations.AddConstraint(
            model_name="redoattempt",
            constraint=models.UniqueConstraint(
                fields=("feedback", "attempt_no"), name="unique_redo_attempt_no"
            ),
        ),
    ]
