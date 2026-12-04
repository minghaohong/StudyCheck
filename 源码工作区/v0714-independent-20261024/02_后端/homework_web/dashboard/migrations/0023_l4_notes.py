# -*- coding: utf-8 -*-
"""逐集笔记一张新表：EpisodeNote（0.15.0 L4）。

只含一张新表、零 AlterField、零 DeleteModel；现有 0019 个迁移文件一个不动。
字段与 ``dashboard/models.py`` 的 EpisodeNote 一一对应。
"""
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("dashboard", "0022_o2_badges"),
    ]

    operations = [
        migrations.CreateModel(
            name="EpisodeNote",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("student_id", models.CharField(max_length=128, verbose_name="学生标识")),
                ("school_name", models.CharField(max_length=120, verbose_name="学校")),
                ("course_key", models.CharField(max_length=120, verbose_name="课程包标识")),
                ("course_title", models.CharField(blank=True, max_length=160, verbose_name="课程标题")),
                ("episode_number", models.PositiveIntegerField(verbose_name="集号")),
                ("position_seconds", models.PositiveIntegerField(default=0, verbose_name="集内时间点（秒）")),
                ("content", models.TextField(verbose_name="笔记内容")),
                ("created_at", models.DateTimeField(auto_now_add=True, verbose_name="记笔记时间")),
                ("updated_at", models.DateTimeField(auto_now=True, verbose_name="最后修改时间")),
            ],
            options={
                "ordering": ("-created_at", "-id"),
                "verbose_name": "逐集笔记",
                "verbose_name_plural": "逐集笔记",
                "indexes": [
                    models.Index(fields=("student_id", "school_name"), name="note_owner_idx"),
                    models.Index(fields=("student_id", "school_name", "course_key"), name="note_owner_course_idx"),
                ],
            },
        ),
    ]
