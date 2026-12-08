# -*- coding: utf-8 -*-
"""生生互评两张新表：PeerReviewConfig + PeerReviewAssignment（0.15.0 L5）。

只含两张新表、零 AlterField、零 DeleteModel；现有 0023 个迁移文件一个不动。
字段与 ``dashboard/models.py`` 的两个新模型一一对应。
编号 0027 是临时的：0.15.0 四线（L2/O2/O4/L4）落盘时重排过一次，本轮
与其它并行线合落时再重排，见 VERIFICATION.md。
"""
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("dashboard", "0026_watch_camera"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.CreateModel(
            name="PeerReviewConfig",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("enabled", models.BooleanField(default=True, verbose_name="启用互评")),
                ("reviews_per_student", models.PositiveSmallIntegerField(default=2, verbose_name="每人评几份")),
                ("flag_threshold", models.PositiveSmallIntegerField(default=30, verbose_name="放水标旗阈值（百分制分差）")),
                ("allocated_at", models.DateTimeField(blank=True, null=True, verbose_name="最近一次分配时间")),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("allocated_by", models.ForeignKey(blank=True, null=True, on_delete=models.SET_NULL, related_name="peer_review_allocations", to=settings.AUTH_USER_MODEL, verbose_name="分配人")),
                ("assignment", models.OneToOneField(on_delete=models.CASCADE, related_name="peer_review_config", to="dashboard.assignment", verbose_name="作业")),
            ],
            options={
                "ordering": ("-created_at", "-id"),
                "verbose_name": "互评配置",
                "verbose_name_plural": "互评配置",
            },
        ),
        migrations.CreateModel(
            name="PeerReviewAssignment",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("reviewer_student_id", models.CharField(max_length=128, verbose_name="互评人")),
                ("reviewer_school_name", models.CharField(max_length=120, verbose_name="互评人学校")),
                ("target_review_record_id", models.PositiveBigIntegerField(db_index=True, verbose_name="被评提交评审记录 ID")),
                ("target_student_id", models.CharField(max_length=128, verbose_name="被评学生")),
                ("target_school_name", models.CharField(max_length=120, verbose_name="被评学生学校")),
                ("target_submission_id", models.CharField(blank=True, max_length=128, verbose_name="被评提交编号")),
                ("status", models.CharField(choices=[("pending", "待批改"), ("submitted", "已提交")], default="pending", max_length=16, verbose_name="状态")),
                ("rubric_scores", models.JSONField(blank=True, default=list, verbose_name="互评分项得分")),
                ("peer_score_percent", models.FloatField(blank=True, null=True, verbose_name="互评百分制分")),
                ("comment", models.TextField(blank=True, verbose_name="互评评语")),
                ("flagged", models.BooleanField(default=False, verbose_name="分差过大标旗")),
                ("flag_reason", models.CharField(blank=True, max_length=240, verbose_name="标旗原因")),
                ("submitted_at", models.DateTimeField(blank=True, null=True, verbose_name="提交时间")),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("config", models.ForeignKey(on_delete=models.CASCADE, related_name="review_assignments", to="dashboard.peerreviewconfig", verbose_name="互评配置")),
            ],
            options={
                "ordering": ("-created_at", "-id"),
                "verbose_name": "互评分配",
                "verbose_name_plural": "互评分配",
                "indexes": [
                    models.Index(fields=("reviewer_student_id", "reviewer_school_name"), name="peer_review_reviewer_idx"),
                    models.Index(fields=("config", "status"), name="peer_review_config_status_idx"),
                ],
                "constraints": [
                    models.UniqueConstraint(fields=("config", "reviewer_student_id", "reviewer_school_name", "target_review_record_id"), name="unique_peer_review_target"),
                ],
            },
        ),
    ]
