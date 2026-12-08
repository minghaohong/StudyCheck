# -*- coding: utf-8 -*-
"""成绩构成权重一张新表：GradeWeight（0.15.0 L6）。

只含一张新表、零 AlterField、零 DeleteModel；现有 0023 个迁移文件一个不动。
字段与 ``dashboard/models.py`` 的 GradeWeight 一一对应。
编号 0028 是临时的：0.15.0 各线合落时重排（0.15.0 第一批 L2/O2/O4/L4
三处迁移都叫 0020 时就是这么处理的）。
"""
from django.conf import settings
from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):

    dependencies = [
        ("dashboard", "0027_peer_review"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.CreateModel(
            name="GradeWeight",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("video_weight", models.PositiveSmallIntegerField(default=0, verbose_name="视频完成权重(%)")),
                ("submission_weight", models.PositiveSmallIntegerField(default=0, verbose_name="作业提交权重(%)")),
                ("teacher_weight", models.PositiveSmallIntegerField(default=0, verbose_name="教师终审权重(%)")),
                ("change_history", models.JSONField(blank=True, default=list, verbose_name="权重调整记录")),
                ("created_at", models.DateTimeField(auto_now_add=True, verbose_name="创建时间")),
                ("updated_at", models.DateTimeField(auto_now=True, verbose_name="最后修改时间")),
                ("library_item", models.OneToOneField(on_delete=django.db.models.deletion.PROTECT, related_name="grade_weight", to="dashboard.libraryitem", verbose_name="课程包")),
                ("updated_by", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="grade_weight_updates", to=settings.AUTH_USER_MODEL, verbose_name="最后修改人")),
            ],
            options={
                "ordering": ("library_item__course_key",),
                "verbose_name": "成绩构成权重",
                "verbose_name_plural": "成绩构成权重",
            },
        ),
    ]
