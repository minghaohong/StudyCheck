# -*- coding: utf-8 -*-
"""GroupRoster 加在学状态 status（prof-20261208 I06）。

只含一个 AddField：exited 的行不参与离群比对；30 天无动态只进移出候选表、
报老师逐人确认，永不自动删。默认 active，老数据全部保持在学。
迁移号 0031：I08 已占 0030，按当时 HEAD 重排（原 staging 号 0027）。
"""
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("dashboard", "0030_library_start_at"),
    ]

    operations = [
        migrations.AddField(
            model_name="grouproster",
            name="status",
            field=models.CharField(choices=[("active", "在学"), ("paused", "暂停"), ("exited", "已退出")], db_index=True, default="active", max_length=16, verbose_name="在学状态"),
        ),
    ]
