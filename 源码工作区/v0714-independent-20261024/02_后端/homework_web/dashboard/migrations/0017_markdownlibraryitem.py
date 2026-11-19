from django.conf import settings
from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):
    dependencies = [
        ("dashboard", "0016_wechatexecutor_reportdelivery"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.CreateModel(
            name="MarkdownLibraryItem",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("title", models.CharField(max_length=160, verbose_name="资料名称")),
                ("source_filename", models.CharField(max_length=255, verbose_name="原文件名")),
                ("source_sha256", models.CharField(max_length=64, unique=True, verbose_name="内容摘要")),
                ("source_markdown", models.TextField(verbose_name="Markdown 原文")),
                ("validation", models.JSONField(default=dict, verbose_name="标准校验结果")),
                ("status", models.CharField(choices=[("validated", "结构已验证"), ("approved", "可下发")], default="validated", max_length=12, verbose_name="验收状态")),
                ("review_note", models.TextField(blank=True, verbose_name="内容复核备注")),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("created_by", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, to=settings.AUTH_USER_MODEL)),
            ],
            options={"ordering": ("-created_at", "-id")},
        ),
    ]
