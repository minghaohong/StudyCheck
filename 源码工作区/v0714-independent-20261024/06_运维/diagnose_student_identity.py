"""Read-only production identity diagnostic. Run from homework_web directory."""

import os
import sqlite3
import sys

sys.path.insert(0, os.getcwd())

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "homework_web.settings")

import django

django.setup()

from accounts.models import Profile
from django.conf import settings

name = os.environ.get("STUDYCHECK_DIAG_STUDENT", "").strip()
profiles = list(
    Profile.objects.filter(student_name__contains=name).values(
        "user__username", "student_name", "school_name", "role", "user__is_active"
    )
)
print("profiles", profiles)

with sqlite3.connect(settings.REVIEW_DATABASE_PATH) as connection:
    connection.row_factory = sqlite3.Row
    for table in ("student_cloud_profiles", "review_results", "resubmit_requests"):
        columns = [row[1] for row in connection.execute(f"PRAGMA table_info({table})")]
        if "student_name" not in columns:
            print(table, "no_student_name_column")
            continue
        rows = connection.execute(
            f"SELECT * FROM {table} WHERE student_name LIKE ?", (f"%{name}%",)
        ).fetchall()
        safe_fields = {
            "student_name", "school_name", "assignment_key", "status",
            "request_id", "updated_at", "created_at",
        }
        print(table, len(rows), [
            {key: row[key] for key in row.keys() if key in safe_fields}
            for row in rows
        ])
