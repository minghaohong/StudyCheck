"""Read-only integration acceptance for the candidate release."""

from __future__ import annotations

import csv
import json
import os
import re
import sys


release, manifest_path, csv_path = sys.argv[1:4]
web_root = os.path.join(release, "cloud_services", "homework_web")
sys.path.insert(0, web_root)
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "homework_web.settings")
os.environ["DJANGO_DATABASE_PATH"] = "/srv/studycheck/runtime/data/accounts.sqlite3"
os.environ["REVIEW_DATABASE_PATH"] = "/srv/studycheck/runtime/data/review_results.sqlite3"
os.environ["PERSONAL_LINEAGE_MANIFEST_PATH"] = manifest_path
os.environ["PERSONAL_LINEAGE_SCHEDULE_PATH"] = "/srv/studycheck/runtime/data/personal_episode_schedule.sqlite3"
os.environ["PERSONAL_HOMEWORK_BASELINE_PATH"] = "/srv/studycheck/runtime/data/personal_homework_baseline.json"

import django

django.setup()

from django.contrib.auth import get_user_model
from django.test import RequestFactory
from dashboard.personal_lineage import _build


def number(value: str) -> int:
    return int(float(re.search(r"\d+(?:\.\d+)?", str(value)).group(0)))


expected = {}
with open(csv_path, encoding="utf-8-sig", newline="") as handle:
    for row in csv.DictReader(handle):
        expected[(row["学校"].strip(), row["姓名"].strip())] = {
            "completed": number(row["已完成提交数"]),
            "target": number(row["总共要完成"]),
        }

user = get_user_model().objects.filter(is_superuser=True).order_by("id").first()
request = RequestFactory().get("/teacher/api/personal-lineage")
request.user = user
payload = _build(request)
assert payload.get("ok"), payload
actual = {(row["school"], row["name"]): row for row in payload["students"]}
assert len(actual) == 91 and set(actual) == set(expected)
assert payload["summary"]["target"] == 9528
assert payload["summary"]["report_calibration"] == 3244
assert sum(row["group"] == "产品经理学习小组" for row in actual.values()) == 12
for identity, baseline in expected.items():
    row = actual[identity]
    assert row["target_video_count"] == baseline["target"], (identity, row, baseline)
    assert row["recognized_unique_count"] >= baseline["completed"], (identity, row, baseline)

group_request = RequestFactory().get("/teacher/api/personal-lineage", {"group": "产品经理学习小组"})
group_request.user = user
group_payload = _build(group_request)
assert group_payload.get("ok") and len(group_payload["students"]) == 12, group_payload
print(json.dumps({
    "ok": True,
    "people": len(actual),
    "product_manager": len(group_payload["students"]),
    "target": payload["summary"]["target"],
    "report_calibration": payload["summary"]["report_calibration"],
    "recognized": sum(row["recognized_unique_count"] for row in actual.values()),
    "csv_floor": sum(row["completed"] for row in expected.values()),
}, ensure_ascii=False))
