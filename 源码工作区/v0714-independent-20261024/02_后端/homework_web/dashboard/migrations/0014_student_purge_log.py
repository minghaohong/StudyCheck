from django.conf import settings
from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):

    dependencies = [
        ("dashboard", "0013_today_board"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.CreateModel(
            name="StudentPurgeLog",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("student_name", models.CharField(db_index=True, max_length=80, verbose_name="学生")),
                ("school_name", models.CharField(blank=True, max_length=120, verbose_name="学校")),
                ("counts", models.JSONField(blank=True, default=dict, verbose_name="清除行数")),
                ("backup_path", models.CharField(blank=True, max_length=400, verbose_name="备份文件")),
                ("reason", models.CharField(blank=True, max_length=240, verbose_name="原因")),
                ("created_at", models.DateTimeField(auto_now_add=True, verbose_name="操作时间")),
                ("operator", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="student_purges", to=settings.AUTH_USER_MODEL, verbose_name="操作人")),
            ],
            options={
                "verbose_name": "开除记录",
                "verbose_name_plural": "开除记录",
                "ordering": ("-created_at", "-id"),
            },
        ),
    ]
