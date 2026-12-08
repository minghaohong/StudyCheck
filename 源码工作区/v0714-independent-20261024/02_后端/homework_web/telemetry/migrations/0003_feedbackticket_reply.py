# 错误日志反馈（2026-12-06）：工单加处理回复字段，供教师写回复、学生经 my_feedback 看到。
# 只增字段，不改既有表语义。

from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("telemetry", "0002_telemetry_merge"),
    ]

    operations = [
        migrations.AddField(
            model_name="feedbackticket",
            name="reply",
            field=models.TextField(
                blank=True,
                default="",
                verbose_name="处理回复",
            ),
        ),
    ]
