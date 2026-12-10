# -*- coding: utf-8 -*-
"""LibraryItem 加课程开始时间 start_at（prof-20261208 I08）。

只含一个 AddField + 一次回填：start_at 为空时用 published_at（上架时间）
回填；从未上架过的保持 NULL（诚实缺口，不猜日期）。个人截止不受影响，
仍在 ClaimRecord.deadline_at 上。迁移号 0030：原 staging 号 0028 与 L5/L6/L7 已占号段冲突，落盘时重排为 0030，
依赖改为当前链尾 0029_episode_discussion。
"""
from django.db import migrations, models


def backfill_start_at(apps, schema_editor):
    LibraryItem = apps.get_model("dashboard", "LibraryItem")
    LibraryItem.objects.filter(start_at__isnull=True, published_at__isnull=False).update(
        start_at=models.F("published_at")
    )


def noop(apps, schema_editor):
    pass


class Migration(migrations.Migration):

    dependencies = [
        ("dashboard", "0029_episode_discussion"),
    ]

    operations = [
        migrations.AddField(
            model_name="libraryitem",
            name="start_at",
            field=models.DateTimeField(blank=True, null=True, verbose_name="课程开始时间"),
        ),
        migrations.RunPython(backfill_start_at, noop),
    ]
