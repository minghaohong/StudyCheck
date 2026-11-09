"""Read-only comparison between the supplied 91-person CSV and live lineage output."""

import csv
import json
import os
import sys


CSV_PATH = sys.argv[1]
RELEASE = "/srv/studycheck/current/cloud_services/homework_web"
sys.path.insert(0, RELEASE)
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "homework_web.settings")
os.environ["DJANGO_DATABASE_PATH"] = "/srv/studycheck/runtime/data/accounts.sqlite3"
os.environ["REVIEW_DATABASE_PATH"] = "/srv/studycheck/runtime/data/review_results.sqlite3"
os.environ["PERSONAL_LINEAGE_MANIFEST_PATH"] = "/srv/studycheck/runtime/data/personal_episode_lineage.json"
os.environ["PERSONAL_LINEAGE_SCHEDULE_PATH"] = "/srv/studycheck/runtime/data/personal_episode_schedule.sqlite3"
os.environ["PERSONAL_HOMEWORK_BASELINE_PATH"] = "/srv/studycheck/runtime/data/personal_homework_baseline.json"

import django

django.setup()

from django.contrib.auth import get_user_model
from django.test import RequestFactory
from dashboard.personal_lineage import _build


def prefixed(value, prefix):
    return float(str(value).strip()[len(prefix):].rstrip("%"))


csv_rows = {}
with open(CSV_PATH, "r", encoding="utf-8-sig", newline="") as handle:
    for row in csv.DictReader(handle):
        identity = (row["学校"].strip(), row["姓名"].strip())
        csv_rows[identity] = {
            "direction": row["方向"].strip(),
            "completed": prefixed(row["已完成提交数"], "累计完成："),
            "total": prefixed(row["总共要完成"], "总共要完成："),
        }

user = get_user_model().objects.filter(is_superuser=True).order_by("id").first()
request = RequestFactory().get("/teacher/api/personal-lineage")
request.user = user
payload = _build(request)
if not payload.get("ok"):
    raise SystemExit(json.dumps(payload, ensure_ascii=False))
live_rows = {
    (row["school"], row["name"]): {
        "completed": row["recognized_unique_count"],
        "target": row["target_video_count"],
        "group": row["group"],
        "baseline": row["student_report_or_cloud_baseline_count"],
        "watched": row["measured_watch_count"],
        "filled": row["filled_count"],
    }
    for row in payload["students"]
}
for row in live_rows.values():
    row["max_basis"] = max(row["baseline"], row["watched"], row["filled"])

overlap = sorted(csv_rows.keys() & live_rows.keys())
only_csv = sorted(csv_rows.keys() - live_rows.keys())
only_live = sorted(live_rows.keys() - csv_rows.keys())
diffs = []
max_basis_diffs = []
target_diffs = []
for identity in overlap:
    csv_row = csv_rows[identity]
    live = live_rows[identity]
    if csv_row["completed"] != live["completed"] or csv_row["total"] != live["target"]:
        diffs.append({"identity": identity, "csv": csv_row, "live": live})
    if csv_row["completed"] != live["max_basis"]:
        max_basis_diffs.append({"identity": identity, "csv_completed": csv_row["completed"], "live": live})
    if csv_row["total"] != live["target"]:
        target_diffs.append({"identity": identity, "csv_total": csv_row["total"], "live_target": live["target"]})

print(json.dumps({
    "csv_count": len(csv_rows),
    "live_lineage_count": len(live_rows),
    "overlap_count": len(overlap),
    "only_csv_count": len(only_csv),
    "only_csv": only_csv,
    "only_live_count": len(only_live),
    "only_live": only_live,
    "value_diff_count": len(diffs),
    "max_basis_diff_count": len(max_basis_diffs),
    "max_basis_diffs": max_basis_diffs,
    "target_diff_count": len(target_diffs),
    "target_diffs": target_diffs,
}, ensure_ascii=False, indent=2))
