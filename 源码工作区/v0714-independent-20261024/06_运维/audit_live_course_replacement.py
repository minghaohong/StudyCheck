"""Read-only audit for students whose cloud personal course differs from manifest."""

import json
import os
import sqlite3
import sys
from collections import defaultdict
from pathlib import Path

sys.path.insert(0, "/srv/studycheck/current/cloud_services/homework_web")
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "homework_web.settings")

from dashboard.course_lineage import episode_key


root = Path("/srv/studycheck/runtime/data")
manifest = json.loads((root / "personal_episode_lineage.json").read_text(encoding="utf-8"))
students = {(row["school"], row["name"]): row for row in manifest["students"]}
profiles = defaultdict(list)
with sqlite3.connect(root / "review_results.sqlite3") as connection:
    connection.row_factory = sqlite3.Row
    for row in connection.execute("SELECT student_name, school_name, snapshot_json FROM student_cloud_profiles"):
        profiles[(row["school_name"], row["student_name"])].append(row["snapshot_json"])

results = []
for identity, student in students.items():
    valid = {item["key"] for item in student.get("episodes", [])}
    cloud_keys = set()
    course_names = set()
    for raw in profiles.get(identity, []):
        try:
            snapshot = json.loads(raw or "{}")
        except (TypeError, ValueError):
            continue
        courses = ((snapshot.get("progress") or {}).get("courses") or {})
        for course_name, course in courses.items():
            if not isinstance(course, dict):
                continue
            path = str(course.get("markdown_path") or "")
            if "逐集个人作业" not in str(course_name) and "逐集个人作业" not in path:
                continue
            course_names.add(str(course_name))
            for item in (course.get("items") or {}).values():
                if isinstance(item, dict):
                    key = episode_key(item.get("url") or "")
                    if key:
                        cloud_keys.add(key)
    matched = cloud_keys & valid
    unmatched = cloud_keys - valid
    if cloud_keys and (not matched or unmatched):
        results.append({
            "student_id": student["student_id"],
            "name": student["name"],
            "school": student["school"],
            "cloud_episode_count": len(cloud_keys),
            "matched_count": len(matched),
            "unmatched_count": len(unmatched),
            "course_names": sorted(course_names),
            "unmatched_examples": sorted(unmatched)[:10],
        })

print(json.dumps({"people_checked": len(students), "replacement_signals": results}, ensure_ascii=False, indent=2))
