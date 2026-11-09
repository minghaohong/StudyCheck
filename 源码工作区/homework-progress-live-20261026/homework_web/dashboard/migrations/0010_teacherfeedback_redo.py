# -*- coding: utf-8 -*-
"""v0.6.0：教师退回后开放补做。"""

from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("dashboard", "0009_assignment_self_check_pass_score"),
    ]

    operations = [
        migrations.AddField(
            model_name="teacherfeedback",
            name="redo_allowed",
            field=models.BooleanField(default=False, verbose_name="允许补做"),
        ),
        migrations.AddField(
            model_name="teacherfeedback",
            name="redo_deadline_at",
            field=models.DateTimeField(blank=True, null=True, verbose_name="补做截止"),
        ),
        migrations.AddField(
            model_name="teacherfeedback",
            name="redo_max_attempts",
            field=models.PositiveSmallIntegerField(default=1, verbose_name="允许补做次数"),
        ),
        migrations.AddField(
            model_name="teacherfeedback",
            name="redo_note",
            field=models.TextField(blank=True, verbose_name="补做要求"),
        ),
        migrations.AddField(
            model_name="teacherfeedback",
            name="answer_window_extra_minutes",
            field=models.PositiveSmallIntegerField(default=0, verbose_name="补做答题时长(分钟)"),
        ),
    ]
