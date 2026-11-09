from django.conf import settings
from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):
    dependencies = [("accounts", "0001_initial"), ("dashboard", "0007_studentnotification")]
    operations = [
        migrations.CreateModel(
            name="StudentGroup",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("name", models.CharField(max_length=80, verbose_name="分组名称")),
                ("school_name", models.CharField(max_length=120, verbose_name="学校")),
                ("description", models.CharField(blank=True, max_length=240, verbose_name="分组说明")),
                ("is_active", models.BooleanField(default=True, verbose_name="启用")),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("created_by", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="created_student_groups", to=settings.AUTH_USER_MODEL)),
                ("members", models.ManyToManyField(blank=True, related_name="student_groups", to="accounts.profile", verbose_name="学生")),
            ],
            options={"ordering": ("school_name", "name")},
        ),
        migrations.AddConstraint(model_name="studentgroup", constraint=models.UniqueConstraint(fields=("school_name", "name"), name="unique_student_group_in_school")),
        migrations.AddField(model_name="assignment", name="target_groups", field=models.ManyToManyField(blank=True, related_name="assignments", to="dashboard.studentgroup", verbose_name="目标分组")),
    ]
