# -*- coding: utf-8 -*-
"""提醒关闭记录一张新表：ReminderDismissal（0.15.0 第二批第 6 项）。

只含一张新表、零 AlterField、零 DeleteModel。字段与
``dashboard/models.py`` 的 ReminderDismissal 一一对应。落盘时迁移号须按
当时 HEAD 重排（本批 staging 临时号 0025）。
"""
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("dashboard", "0024_group_roster"),
    ]

    operations = [
        migrations.CreateModel(
            name="ReminderDismissal",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("school_name", models.CharField(db_index=True, max_length=120, verbose_name="学校")),
                ("student_name", models.CharField(db_index=True, max_length=80, verbose_name="姓名")),
                ("reminder_kind", models.CharField(db_index=True, max_length=40, verbose_name="提醒类型")),
                ("dismissed_at", models.DateTimeField(auto_now_add=True, verbose_name="关闭时间")),
            ],
            options={
                "ordering": ("-dismissed_at", "-id"),
                "verbose_name": "提醒关闭记录",
                "verbose_name_plural": "提醒关闭记录",
                "indexes": [
                    models.Index(fields=("school_name", "student_name", "reminder_kind"), name="dismissal_owner_idx"),
                ],
            },
        ),
    ]
