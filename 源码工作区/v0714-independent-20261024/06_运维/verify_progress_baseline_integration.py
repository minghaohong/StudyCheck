"""Read-only integration check against production data using a staged release."""

import json
import os
import sys


RELEASE = os.getenv(
    "STUDYCHECK_VERIFY_RELEASE",
    "/srv/studycheck/releases/sc-20261106-066-homework-baseline/cloud_services/homework_web",
)
sys.path.insert(0, RELEASE)
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "homework_web.settings")
os.environ["DJANGO_DATABASE_PATH"] = "/srv/studycheck/runtime/data/accounts.sqlite3"
os.environ["REVIEW_DATABASE_PATH"] = "/srv/studycheck/runtime/data/review_results.sqlite3"
os.environ["PERSONAL_LINEAGE_MANIFEST_PATH"] = "/srv/studycheck/runtime/data/personal_episode_lineage.json"
os.environ["PERSONAL_LINEAGE_SCHEDULE_PATH"] = "/srv/studycheck/runtime/data/personal_episode_schedule.sqlite3"
os.environ["PERSONAL_HOMEWORK_BASELINE_PATH"] = os.getenv(
    "STUDYCHECK_VERIFY_BASELINE",
    "/tmp/personal_homework_baseline_20261106.json",
)

import django

django.setup()

from django.contrib.auth import get_user_model
from django.test import RequestFactory

from dashboard.personal_lineage import _build


User = get_user_model()
user = User.objects.filter(is_superuser=True).order_by("id").first()
if user is None:
    raise SystemExit("no admin user available for read-only integration check")
request = RequestFactory().get("/teacher/api/personal-lineage")
request.user = user
result = _build(request)
if not result.get("ok"):
    raise SystemExit(json.dumps(result, ensure_ascii=False))
rows = result.get("homework_students") or []
if len(rows) != 62:
    raise SystemExit(f"expected 62 baseline students, got {len(rows)}")
identities = {(row["school_name"], row["student_name"]) for row in rows}
if len(identities) != len(rows):
    raise SystemExit("duplicate identity in homework tracking output")
print(json.dumps({
    "ok": True,
    "admin": user.username,
    "homework_summary": result.get("homework_summary"),
    "cutoff": result.get("homework_cutoff_at"),
    "sample_first": rows[0],
    "sample_last": rows[-1],
}, ensure_ascii=False, indent=2))
