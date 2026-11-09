import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):
    initial = True
    dependencies = [migrations.swappable_dependency(settings.AUTH_USER_MODEL)]
    operations = [
        migrations.CreateModel(
            name="Assignment",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("title", models.CharField(max_length=160, verbose_name="作业名称")),
                ("school_name", models.CharField(max_length=120, verbose_name="学校")),
                ("audience", models.CharField(blank=True, max_length=160, verbose_name="适用班级/对象")),
                ("task_version", models.PositiveIntegerField(default=1, verbose_name="任务版本")),
                ("rubric_version", models.CharField(default="v1", max_length=40, verbose_name="量表版本")),
                ("instructions", models.TextField(blank=True, verbose_name="学习目标与要求")),
                ("opens_at", models.DateTimeField(blank=True, null=True, verbose_name="开放时间")),
                ("deadline_at", models.DateTimeField(blank=True, null=True, verbose_name="截止时间")),
                ("status", models.CharField(choices=[("draft", "草稿"), ("published", "已发布"), ("closed", "已关闭")], default="draft", max_length=16, verbose_name="状态")),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("created_by", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="created_assignments", to=settings.AUTH_USER_MODEL)),
            ],
            options={"ordering": ("-updated_at", "-id")},
        ),
        migrations.CreateModel(
            name="TeacherFeedback",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("review_record_id", models.PositiveBigIntegerField(db_index=True, verbose_name="评审记录 ID")),
                ("school_name", models.CharField(max_length=120, verbose_name="学校")),
                ("student_name", models.CharField(max_length=80, verbose_name="学生")),
                ("assignment_name", models.CharField(max_length=160, verbose_name="作业")),
                ("decision", models.CharField(choices=[("approved", "确认通过"), ("returned", "退回修改")], max_length=16, verbose_name="教师结论")),
                ("comment", models.TextField(blank=True, verbose_name="教师反馈")),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("reviewer", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="teacher_feedback", to=settings.AUTH_USER_MODEL)),
            ],
            options={"ordering": ("-created_at", "-id")},
        ),
    ]
