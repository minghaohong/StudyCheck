"""assignment_delivery: stable assignment_id, rule fields, and version snapshots.

The migration is intentionally split so it can run on BOTH a fresh database and a
database that already contains legacy Assignment rows:
  1. add the new columns (assignment_id starts blank/non-unique);
  2. create the AssignmentVersion snapshot table;
  3. backfill a unique public assignment_id for every legacy row;
  4. only then promote assignment_id to unique.
"""
import uuid

import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models


def backfill_assignment_public_ids(apps, schema_editor):
    Assignment = apps.get_model("dashboard", "Assignment")
    existing = set(
        Assignment.objects.exclude(assignment_id="").values_list("assignment_id", flat=True)
    )
    for assignment in Assignment.objects.all():
        if assignment.assignment_id:
            continue
        candidate = "A-" + uuid.uuid4().hex[:12]
        while candidate in existing:
            candidate = "A-" + uuid.uuid4().hex[:12]
        existing.add(candidate)
        assignment.assignment_id = candidate
        assignment.save(update_fields=["assignment_id"])


class Migration(migrations.Migration):
    dependencies = [("dashboard", "0002_teacherfeedback_submission_link")]

    operations = [
        migrations.AddField(
            model_name="assignment",
            name="assignment_id",
            field=models.CharField(blank=True, default="", max_length=40, verbose_name="公开编号"),
        ),
        migrations.AddField(
            model_name="assignment",
            name="required_videos",
            field=models.JSONField(blank=True, default=list, verbose_name="必看视频"),
        ),
        migrations.AddField(
            model_name="assignment",
            name="min_learning_seconds",
            field=models.PositiveIntegerField(default=0, verbose_name="最低学习时长(秒)"),
        ),
        migrations.AddField(
            model_name="assignment",
            name="fields_schema",
            field=models.JSONField(blank=True, default=dict, verbose_name="作业字段定义"),
        ),
        migrations.AddField(
            model_name="assignment",
            name="rubric",
            field=models.JSONField(blank=True, default=dict, verbose_name="评分量表"),
        ),
        migrations.CreateModel(
            name="AssignmentVersion",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("task_version", models.PositiveIntegerField(verbose_name="任务版本")),
                ("rubric_version", models.CharField(default="v1", max_length=40, verbose_name="量表版本")),
                ("snapshot", models.JSONField(default=dict, verbose_name="规则快照")),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                (
                    "assignment",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="versions",
                        to="dashboard.assignment",
                        verbose_name="作业",
                    ),
                ),
                (
                    "created_by",
                    models.ForeignKey(
                        blank=True,
                        null=True,
                        on_delete=django.db.models.deletion.SET_NULL,
                        related_name="assignment_versions",
                        to=settings.AUTH_USER_MODEL,
                        verbose_name="操作人",
                    ),
                ),
            ],
            options={
                "ordering": ("-task_version", "-id"),
            },
        ),
        migrations.AddConstraint(
            model_name="assignmentversion",
            constraint=models.UniqueConstraint(
                fields=("assignment", "task_version"),
                name="unique_assignment_task_version",
            ),
        ),
        migrations.RunPython(backfill_assignment_public_ids, migrations.RunPython.noop),
        migrations.AlterField(
            model_name="assignment",
            name="assignment_id",
            field=models.CharField(blank=True, default="", max_length=40, unique=True, verbose_name="公开编号"),
        ),
    ]
