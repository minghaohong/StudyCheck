"""Preview reconciled old/new personal episode progress without DB writes."""

from __future__ import annotations

import json
import sqlite3
import sys
from collections import defaultdict
from pathlib import Path

BASE = Path(__file__).resolve().parent
sys.path.insert(0, str(BASE.parent / "02_后端" / "homework_web"))
from dashboard.course_lineage import summarize_student_lineage


def main():
    folder = BASE / "续学MD_候选_20261101"
    manifest = json.loads((folder / "课程谱系映射.json").read_text(encoding="utf-8"))
    db = sqlite3.connect(f"file:{(BASE / 'studycheck-lineage-review-final-20261101.sqlite3').as_posix()}?mode=ro", uri=True)
    db.row_factory = sqlite3.Row
    profiles = defaultdict(list)
    for row in db.execute("SELECT student_name, school_name, snapshot_json FROM student_cloud_profiles"):
        profiles[(row["school_name"], row["student_name"])].append(row["snapshot_json"])
    reviews = defaultdict(list)
    for row in db.execute("SELECT school_name, student_name, assignment_name, learning_day_key, upload_id FROM review_results"):
        reviews[(row["school_name"], row["student_name"])].append(dict(row))
    output = []
    for student in manifest["students"]:
        key = (student["school"], student["name"])
        snapshots = [json.loads(value or "{}") for value in profiles.get(key, [])]
        merged_courses = {}
        for snapshot in snapshots:
            merged_courses.update(((snapshot.get("progress") or {}).get("courses") or {}))
        summary = summarize_student_lineage(student, {"progress": {"courses": merged_courses}}, reviews.get(key, []))
        summary.update({"name": student["name"], "school": student["school"],
                        "candidate_status": student["candidate_status"], "issues": student["issues"]})
        output.append(summary)
    db.close()
    result_path = folder / "云端新旧版合并预览.json"
    result_path.write_text(json.dumps(output, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({"people": len(output), "baseline": sum(x["student_report_or_cloud_baseline_count"] for x in output),
                      "measured_watch": sum(x["measured_watch_count"] for x in output),
                      "filled": sum(x["filled_count"] for x in output),
                      "receipts": sum(x["receipt_count"] for x in output),
                      "result": str(result_path)}, ensure_ascii=False))


if __name__ == "__main__":
    main()
