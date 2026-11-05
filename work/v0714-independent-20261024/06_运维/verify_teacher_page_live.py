"""Read-only teacher-page acceptance check against the live database.

Verifies the 验收标准 items that can be checked from data: per-person calibers
staying separate, de-duplicated totals never exceeding the original target, and
pacing staying inactive while no schedule dates are set.
"""

import json
import os
import sys
from collections import Counter
from unittest.mock import patch

sys.path.insert(0, "/srv/studycheck/current/cloud_services/homework_web")
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "homework_web.settings")
import django
django.setup()
from django.test import RequestFactory, override_settings
from pathlib import Path
from dashboard import personal_lineage

root = Path("/srv/studycheck/runtime/data")
problems, rows = [], []
with override_settings(REVIEW_DATABASE_PATH=root / "review_results.sqlite3",
                       PERSONAL_LINEAGE_MANIFEST_PATH=root / "personal_episode_lineage.json",
                       PERSONAL_LINEAGE_SCHEDULE_PATH=root / "personal_episode_schedule.sqlite3"):
    with patch.object(personal_lineage, "role_for_user", return_value="admin"):
        summary = {}
        for group in ("计算机学习小组", "电子学习小组"):
            request = RequestFactory().get("/teacher/api/personal-lineage", {"group": group})
            request.user = object()
            result = personal_lineage._build(request)
            assert result["ok"], result
            summary[group] = result["summary"]
            for row in result["students"]:
                rows.append(row)
                target = row["target_video_count"]
                recognized = row["recognized_unique_count"]
                parts = (row["student_report_or_cloud_baseline_count"], row["measured_watch_count"],
                         row["filled_count"], row["receipt_count"])
                if recognized > target:
                    problems.append(f"{row['student_id']} {row['name']}: 去重后{recognized} 超过原目标{target}")
                if row["baseline_basis"] not in ("student_report", "cloud_completed",
                                                 "student_report+cloud_completed", "none"):
                    problems.append(f"{row['student_id']} {row['name']}: 未知基线依据 {row['baseline_basis']!r}")
                if row["remaining_video_count"] != target - recognized:
                    problems.append(f"{row['student_id']} {row['name']}: 剩余{row['remaining_video_count']} != {target}-{recognized}")
                if row["pacing"]["active"] is not False:
                    problems.append(f"{row['student_id']} {row['name']}: 未设日期却显示进度节奏 {row['pacing']}")
                if any(v < 0 for v in parts):
                    problems.append(f"{row['student_id']} {row['name']}: 口径出现负数 {parts}")

print(json.dumps({
    "summary_by_group": summary,
    "people": len(rows),
    "target_total": sum(r["target_video_count"] for r in rows),
    "report_or_cloud_baseline_total": sum(r["student_report_or_cloud_baseline_count"] for r in rows),
    "measured_watch_total": sum(r["measured_watch_count"] for r in rows),
    "filled_total": sum(r["filled_count"] for r in rows),
    "receipt_total": sum(r["receipt_count"] for r in rows),
    "recognized_total": sum(r["recognized_unique_count"] for r in rows),
    "remaining_total": sum(r["remaining_video_count"] for r in rows),
    "basis_breakdown": dict(Counter(r["baseline_basis"] for r in rows)),
    "candidate_status_breakdown": dict(Counter(r["candidate_status"] for r in rows)),
    "review_required": sum(1 for r in rows if r["review_required"]),
    "pacing_active": sum(1 for r in rows if r["pacing"]["active"]),
}, ensure_ascii=False, indent=2))
print(f"\n问题数: {len(problems)}")
for p in problems:
    print(" ", p)

print("\n--- 7 人待核对明细 ---")
for r in rows:
    if r["candidate_status"] == "review_required":
        print(f"  {r['student_id']} {r['name']}（{r['school']}）目标{r['target_video_count']} "
              f"基线{r['student_report_or_cloud_baseline_count']}({r['baseline_basis']}) "
              f"实测{r['measured_watch_count']} 填写{r['filled_count']} 回执{r['receipt_count']} "
              f"剩余{r['remaining_video_count']}\n    issues={r['issues']}")
