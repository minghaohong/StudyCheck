# -*- coding: utf-8 -*-
"""教师反馈增加「分项得分」。

对应需求：作业里已经存了评分量表（`Assignment.rubric`），但打分表单只有
一个 0–100 的总分，量表从来没被用上。这个字段存每项的实得分，
`teacher_score` 由各项之和自动汇总。
"""

from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("dashboard", "0017_markdownlibraryitem"),
    ]

    operations = [
        migrations.AddField(
            model_name="teacherfeedback",
            name="rubric_scores",
            field=models.JSONField(blank=True, default=list, verbose_name="分项得分"),
        ),
    ]
