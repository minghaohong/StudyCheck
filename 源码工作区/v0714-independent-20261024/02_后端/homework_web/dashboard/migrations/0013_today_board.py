from django.conf import settings
from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):

    dependencies = [
        ("dashboard", "0012_masteredissue"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.CreateModel(
            name="BoardSetting",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("board_key", models.CharField(max_length=160, unique=True, verbose_name="看板键")),
                ("board_label", models.CharField(blank=True, max_length=200, verbose_name="看板名称")),
                ("kind", models.CharField(choices=[("formal", "正式作业"), ("test", "测试作业")], default="test", max_length=8, verbose_name="性质")),
                ("archived", models.BooleanField(default=False, verbose_name="已归档")),
                ("note", models.CharField(blank=True, max_length=240, verbose_name="备注")),
                ("updated_at", models.DateTimeField(auto_now=True, verbose_name="最后修改时间")),
                ("updated_by", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="board_settings", to=settings.AUTH_USER_MODEL, verbose_name="最后修改人")),
            ],
            options={
                "verbose_name": "看板设置",
                "verbose_name_plural": "看板设置",
                "ordering": ("-updated_at",),
            },
        ),
        migrations.CreateModel(
            name="BoardStudent",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("board_key", models.CharField(db_index=True, max_length=160, verbose_name="看板键")),
                ("student_name", models.CharField(max_length=80, verbose_name="学生")),
                ("school_name", models.CharField(blank=True, max_length=120, verbose_name="学校")),
                ("is_active", models.BooleanField(default=True, verbose_name="在册")),
                ("note", models.CharField(blank=True, max_length=240, verbose_name="备注")),
                ("created_at", models.DateTimeField(auto_now_add=True)),
            ],
            options={
                "verbose_name": "看板名单",
                "verbose_name_plural": "看板名单",
                "ordering": ("school_name", "student_name"),
                "constraints": [
                    models.UniqueConstraint(fields=("board_key", "student_name"), name="unique_board_student"),
                ],
            },
        ),
        migrations.CreateModel(
            name="StudentLeave",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("school_name", models.CharField(blank=True, max_length=120, verbose_name="学校")),
                ("student_name", models.CharField(max_length=80, verbose_name="学生")),
                ("leave_date", models.DateField(db_index=True, verbose_name="请假日期")),
                ("kind", models.CharField(choices=[("personal", "事假"), ("sick", "病假"), ("guard", "国护/公假"), ("other", "其他")], default="personal", max_length=16, verbose_name="类型")),
                ("reason", models.CharField(blank=True, max_length=240, verbose_name="说明")),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("created_by", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="student_leaves", to=settings.AUTH_USER_MODEL, verbose_name="登记人")),
            ],
            options={
                "verbose_name": "请假登记",
                "verbose_name_plural": "请假登记",
                "ordering": ("-leave_date", "school_name", "student_name"),
                "constraints": [
                    models.UniqueConstraint(fields=("school_name", "student_name", "leave_date"), name="unique_student_leave_day"),
                ],
            },
        ),
        migrations.CreateModel(
            name="BoardDeadline",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("board_key", models.CharField(max_length=160, unique=True, verbose_name="看板键")),
                ("due_at", models.DateTimeField(blank=True, null=True, verbose_name="截止时间")),
                ("note", models.CharField(blank=True, max_length=240, verbose_name="备注")),
                ("updated_at", models.DateTimeField(auto_now=True, verbose_name="最后修改时间")),
                ("updated_by", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="board_deadlines", to=settings.AUTH_USER_MODEL, verbose_name="最后修改人")),
            ],
            options={
                "verbose_name": "看板截止时间",
                "verbose_name_plural": "看板截止时间",
                "ordering": ("-updated_at",),
            },
        ),
    ]
