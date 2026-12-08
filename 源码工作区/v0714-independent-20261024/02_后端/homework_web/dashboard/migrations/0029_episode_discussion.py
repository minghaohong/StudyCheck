# -*- coding: utf-8 -*-
"""逐集问答两张新表：EpisodeDiscussion + EpisodeDiscussionLike（0.15.0 L7）。

只含两张新表、零 AlterField、零 DeleteModel；现有 0023 个迁移文件一个不动。
字段与 ``dashboard/models.py`` 的两个模型一一对应。
"""
import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("dashboard", "0028_grade_weights"),
    ]

    operations = [
        migrations.CreateModel(
            name="EpisodeDiscussion",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("course_key", models.CharField(max_length=120, verbose_name="课程包标识")),
                ("course_title", models.CharField(blank=True, max_length=160, verbose_name="课程标题")),
                ("episode_number", models.PositiveIntegerField(verbose_name="集号")),
                ("parent", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.CASCADE, related_name="replies", to="dashboard.episodediscussion", verbose_name="父贴（空=问题）")),
                ("author_kind", models.CharField(choices=[("student", "学生"), ("teacher", "教师")], default="student", max_length=16, verbose_name="作者身份")),
                ("author_name", models.CharField(max_length=128, verbose_name="作者显示名")),
                ("school_name", models.CharField(blank=True, max_length=120, verbose_name="学校")),
                ("content", models.TextField(verbose_name="内容")),
                ("like_count", models.PositiveIntegerField(default=0, verbose_name="点赞数")),
                ("is_pinned", models.BooleanField(default=False, verbose_name="教师置顶")),
                ("pinned_at", models.DateTimeField(blank=True, null=True, verbose_name="置顶时间")),
                ("created_at", models.DateTimeField(auto_now_add=True, verbose_name="提问/回复时间")),
                ("updated_at", models.DateTimeField(auto_now=True, verbose_name="最后修改时间")),
            ],
            options={
                "ordering": ("-created_at", "-id"),
                "verbose_name": "逐集问答",
                "verbose_name_plural": "逐集问答",
                "indexes": [
                    models.Index(fields=("course_key", "episode_number"), name="discuss_episode_idx"),
                    models.Index(fields=("is_pinned", "-created_at"), name="discuss_pinned_idx"),
                ],
            },
        ),
        migrations.CreateModel(
            name="EpisodeDiscussionLike",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("discussion", models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name="likes", to="dashboard.episodediscussion", verbose_name="问答")),
                ("student_id", models.CharField(max_length=128, verbose_name="点赞学生")),
                ("school_name", models.CharField(max_length=120, verbose_name="学校")),
                ("created_at", models.DateTimeField(auto_now_add=True, verbose_name="点赞时间")),
            ],
            options={
                "verbose_name": "问答点赞",
                "verbose_name_plural": "问答点赞",
                "constraints": [
                    models.UniqueConstraint(fields=("discussion", "student_id", "school_name"), name="unique_discussion_like"),
                ],
            },
        ),
    ]
