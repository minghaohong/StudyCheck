from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("dashboard", "0005_assignment_markdown_source")]

    operations = [
        migrations.AddField(
            model_name="assignment",
            name="priority",
            field=models.PositiveSmallIntegerField(
                choices=[(20, "低"), (50, "普通"), (80, "高"), (100, "紧急")],
                default=50,
                verbose_name="优先级",
            ),
        ),
    ]
