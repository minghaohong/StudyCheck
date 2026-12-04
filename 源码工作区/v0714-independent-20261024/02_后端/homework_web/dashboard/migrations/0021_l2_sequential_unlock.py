# -*- coding: utf-8 -*-
"""L2 闯关 / 顺序解锁：LibraryItem 加 sequential_unlock 开关（0.15.0 第一批）。

只含一个 AddField、零 AlterField、零 DeleteModel；现有 0019 个迁移文件
一个不动。字段默认 False（默认关闭）：已有条目全部保持“任意顺序学习”，
只对教师新开启（或中途手动开启）的包生效；中途开启也不丢进度（解锁判定
只读已有逐集进度）。
"""
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("dashboard", "0020_student_deadlines"),
    ]

    operations = [
        migrations.AddField(
            model_name="libraryitem",
            name="sequential_unlock",
            field=models.BooleanField(default=False, verbose_name="闯关模式"),
        ),
    ]
