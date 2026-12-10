# -*- coding: utf-8 -*-
"""提醒发送记录一张新表：ReminderSendLog（prof-20261208 I09）。

只含一张新表、零 AlterField、零 DeleteModel。字段与
``dashboard/models.py`` 的 ReminderSendLog 一一对应。
迁移号 TBD 占位（XXXX），最终号由发版列车统一编号；依赖链头接 0031_group_roster_status。
"""
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("dashboard", "0031_group_roster_status"),
    ]

    operations = [
        migrations.CreateModel(
            name="ReminderSendLog",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("school_name", models.CharField(db_index=True, max_length=120, verbose_name="学校")),
                ("student_name", models.CharField(db_index=True, max_length=80, verbose_name="姓名")),
                ("reminder_kind", models.CharField(db_index=True, max_length=40, verbose_name="提醒类型")),
                ("status", models.CharField(choices=[("due", "应发"), ("shown", "已展示"), ("suppressed", "被抑制"), ("failed", "发送失败")], db_index=True, default="due", max_length=16, verbose_name="状态")),
                ("data_date", models.DateField(db_index=True, verbose_name="数据日期")),
                ("message", models.TextField(blank=True, verbose_name="提醒文案")),
                ("created_at", models.DateTimeField(auto_now_add=True, verbose_name="记录时间")),
            ],
            options={
                "ordering": ("-data_date", "-created_at", "-id"),
                "verbose_name": "提醒发送记录",
                "verbose_name_plural": "提醒发送记录",
                "indexes": [
                    models.Index(fields=("school_name", "student_name", "reminder_kind", "data_date"), name="reminder_send_owner_idx"),
                ],
            },
        ),
    ]
