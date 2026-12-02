"""Prove the review_required baseline fix is live, using the deployed module.

Read-only. Imports course_lineage through the running release path so the check
exercises exactly the code the web service loads, then reports baseline counts
for students whose continuation MD is still held for review.
"""

import json
import os
import sys
from unittest.mock import patch

sys.path.insert(0, "/srv/studycheck/current/cloud_services/homework_web")
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "homework_web.settings")
import django
django.setup()
from django.test import RequestFactory, override_settings
from pathlib import Path
from dashboard import personal_lineage
from dashboard.course_lineage import summarize_student_lineage

# Show which file the deployed module actually came from.
print("module_file:", summarize_student_lineage.__module__, sys.modules["dashboard.course_lineage"].__file__)
print("has_unconditional_baseline:", "baseline = proposed_baseline" in open(
    sys.modules["dashboard.course_lineage"].__file__, encoding="utf-8").read())

root = Path("/srv/studycheck/runtime/data")
with override_settings(REVIEW_DATABASE_PATH=root / "review_results.sqlite3",
                       PERSONAL_LINEAGE_MANIFEST_PATH=root / "personal_episode_lineage.json",
                       PERSONAL_LINEAGE_SCHEDULE_PATH=root / "personal_episode_schedule.sqlite3"):
    with patch.object(personal_lineage, "role_for_user", return_value="admin"):
        held, held_with_baseline, dropped = [], [], []
        totals = {"people": 0, "target": 0, "baseline": 0, "measured_watch": 0, "filled": 0,
                  "recognized": 0, "remaining": 0}
        for group in ("计算机学习小组", "电子学习小组"):
            request = RequestFactory().get("/teacher/api/personal-lineage", {"group": group})
            request.user = object()
            result = personal_lineage._build(request)
            assert result["ok"], result
            for row in result["students"]:
                totals["people"] += 1
                for src, dst in (("target_video_count", "target"),
                                 ("student_report_or_cloud_baseline_count", "baseline"),
                                 ("measured_watch_count", "measured_watch"),
                                 ("filled_count", "filled"),
                                 ("recognized_unique_count", "recognized"),
                                 ("remaining_video_count", "remaining")):
                    totals[dst] += row[src]
                if row["candidate_status"] != "ready":
                    held.append({"name": row["name"], "school": row["school"],
                                 "candidate_status": row["candidate_status"],
                                 "baseline": row["student_report_or_cloud_baseline_count"],
                                 "target": row["target_video_count"],
                                 "review_required": row["review_required"],
                                 "basis": row["baseline_basis"],
                                 "issues": row["issues"]})
                    if row["student_report_or_cloud_baseline_count"] > 0:
                        held_with_baseline.append(row["name"])
                if row["candidate_status"] != "ready" and row["student_report_or_cloud_baseline_count"] == 0 \
                        and row["baseline_basis"] not in (None, "", "none"):
                    dropped.append(row["name"])
        print(json.dumps({"totals": totals,
                          "held_count": len(held),
                          "held_with_baseline_count": len(held_with_baseline),
                          "held_with_baseline_names": held_with_baseline,
                          "dropped_baseline_names": dropped,
                          "held_detail": held}, ensure_ascii=False, indent=2))
        assert totals["people"] == 79, totals
        assert totals["target"] == 7857, totals
        assert not dropped, f"baseline dropped for {dropped}"
        print("BASELINE_FIX_CONFIRMED" if held_with_baseline else "NO_HELD_STUDENT_WITH_BASELINE")
