from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("dashboard", "0001_initial")]

    operations = [
        migrations.AddField(
            model_name="teacherfeedback",
            name="submission_id",
            field=models.CharField(blank=True, db_index=True, max_length=128, verbose_name="云端提交编号"),
        ),
        migrations.AddField(
            model_name="teacherfeedback",
            name="student_id",
            field=models.CharField(blank=True, max_length=128, verbose_name="学生标识"),
        ),
        migrations.AddField(
            model_name="teacherfeedback",
            name="assignment_key",
            field=models.CharField(blank=True, max_length=256, verbose_name="作业标识"),
        ),
        migrations.AddField(
            model_name="teacherfeedback",
            name="override_status",
            field=models.CharField(blank=True, max_length=32, verbose_name="覆盖 AI 结论"),
        ),
        migrations.AddField(
            model_name="teacherfeedback",
            name="override_reason",
            field=models.TextField(blank=True, verbose_name="覆盖理由"),
        ),
        migrations.AlterField(
            model_name="teacherfeedback",
            name="decision",
            field=models.CharField(
                choices=[("approved", "确认通过"), ("returned", "退回修改"), ("note", "仅备注")],
                max_length=16,
                verbose_name="教师结论",
            ),
        ),
    ]
