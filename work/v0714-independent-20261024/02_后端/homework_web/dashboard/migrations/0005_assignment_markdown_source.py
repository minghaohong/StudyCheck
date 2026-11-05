from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("dashboard", "0004_teacherfeedback_composite_score")]

    operations = [
        migrations.AddField(model_name="assignment", name="source_markdown", field=models.TextField(blank=True, verbose_name="作业 Markdown 原文")),
        migrations.AddField(model_name="assignment", name="source_filename", field=models.CharField(blank=True, max_length=255, verbose_name="Markdown 文件名")),
        migrations.AddField(model_name="assignment", name="source_sha256", field=models.CharField(blank=True, max_length=64, verbose_name="Markdown SHA-256")),
    ]
