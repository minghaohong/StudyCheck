# -*- coding: utf-8 -*-
"""群成员名单一张新表：GroupRoster（0.15.0 第二批第 7 项·离群比对）。

只含一张新表、零 AlterField、零 DeleteModel。字段与
``dashboard/models.py`` 的 GroupRoster 一一对应。落盘时迁移号须按
当时 HEAD 重排（本批 staging 临时号 0024）。
"""
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("dashboard", "0023_l4_notes"),
    ]

    operations = [
        migrations.CreateModel(
            name="GroupRoster",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("group_name", models.CharField(db_index=True, max_length=120, verbose_name="群名")),
                ("school_name", models.CharField(db_index=True, max_length=120, verbose_name="学校")),
                ("student_name", models.CharField(db_index=True, max_length=80, verbose_name="姓名")),
                ("source", models.CharField(blank=True, max_length=120, verbose_name="来源")),
                ("spoken_evidence", models.CharField(blank=True, max_length=240, verbose_name="群发言证据")),
                ("imported_at", models.DateTimeField(auto_now_add=True, verbose_name="导入时间")),
            ],
            options={
                "ordering": ("group_name", "school_name", "student_name"),
                "verbose_name": "群成员名单",
                "verbose_name_plural": "群成员名单",
                "unique_together": {("group_name", "school_name", "student_name")},
                "indexes": [
                    models.Index(fields=("school_name", "student_name"), name="roster_identity_idx"),
                ],
            },
        ),
    ]
