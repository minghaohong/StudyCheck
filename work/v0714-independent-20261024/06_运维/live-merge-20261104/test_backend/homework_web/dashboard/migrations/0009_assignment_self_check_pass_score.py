from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("dashboard", "0008_student_groups")]

    operations = [
        migrations.AddField(
            model_name="assignment",
            name="self_check_pass_score",
            field=models.PositiveSmallIntegerField(default=70, verbose_name="自查通过分数"),
        ),
    ]
