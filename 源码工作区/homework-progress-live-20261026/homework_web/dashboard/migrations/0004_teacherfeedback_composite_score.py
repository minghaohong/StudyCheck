from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("dashboard", "0003_assignment_delivery")]

    operations = [
        migrations.AddField(
            model_name="teacherfeedback",
            name="teacher_score",
            field=models.FloatField(blank=True, null=True, verbose_name="教师评分"),
        ),
        migrations.AddField(
            model_name="teacherfeedback",
            name="ai_weight_percent",
            field=models.PositiveSmallIntegerField(default=40, verbose_name="AI成绩权重(%)"),
        ),
        migrations.AddField(
            model_name="teacherfeedback",
            name="final_score",
            field=models.FloatField(blank=True, null=True, verbose_name="复合最终成绩"),
        ),
    ]
