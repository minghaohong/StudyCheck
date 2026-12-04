# -*- coding: utf-8 -*-
"""课程完成徽章两张新表：BadgeDefinition + StudentBadge（0.15.0 第一批 O2）。

只含两张新表、零 AlterField、零 DeleteModel；现有迁移文件一个不动。
字段与 ``dashboard/models.py`` 的 BadgeDefinition / StudentBadge 一一对应。
``StudentBadge`` 的唯一约束（学生、学校、徽章、scope_key）是颁发幂等的
数据库兜底：``scope_key`` 对课程徽章取 ``course_key``，对满分里程碑取
固定值 ``perfect-score``（每人最多一枚）。
"""
from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):

    dependencies = [
        ("dashboard", "0021_l2_sequential_unlock"),
    ]

    operations = [
        migrations.CreateModel(
            name="BadgeDefinition",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("code", models.CharField(max_length=40, unique=True, verbose_name="徽章编码")),
                ("name", models.CharField(max_length=40, verbose_name="徽章名")),
                ("description", models.CharField(blank=True, max_length=200, verbose_name="徽章文案")),
                ("icon", models.CharField(blank=True, max_length=16, verbose_name="图标")),
                ("kind", models.CharField(choices=[("course", "课程完成"), ("milestone", "里程碑")], default="course", max_length=16, verbose_name="类型")),
                ("is_active", models.BooleanField(default=True, verbose_name="启用")),
                ("created_at", models.DateTimeField(auto_now_add=True, verbose_name="创建时间")),
            ],
            options={"ordering": ("code",), "verbose_name": "徽章定义", "verbose_name_plural": "徽章定义"},
        ),
        migrations.CreateModel(
            name="StudentBadge",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("student_id", models.CharField(max_length=128, verbose_name="学生标识")),
                ("school_name", models.CharField(max_length=120, verbose_name="学校")),
                ("scope_key", models.CharField(max_length=120, verbose_name="颁发范围键")),
                ("detail", models.JSONField(blank=True, default=dict, verbose_name="获奖详情")),
                ("awarded_at", models.DateTimeField(auto_now_add=True, verbose_name="获得时间")),
                ("source", models.CharField(default="sweep", max_length=16, verbose_name="来源")),
                ("badge", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="awards", to="dashboard.badgedefinition", verbose_name="徽章")),
                ("library_item", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="badge_awards", to="dashboard.libraryitem", verbose_name="关联课程")),
            ],
            options={
                "ordering": ("-awarded_at", "-id"),
                "verbose_name": "学生获奖记录",
                "verbose_name_plural": "学生获奖记录",
                "constraints": [
                    models.UniqueConstraint(
                        fields=("student_id", "school_name", "badge", "scope_key"),
                        name="unique_student_badge_scope",
                    )
                ],
            },
        ),
    ]
