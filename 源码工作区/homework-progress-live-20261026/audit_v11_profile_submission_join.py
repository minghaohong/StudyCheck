"""Read-only comparison of exact free-arrangement profile progress and submissions."""
import json
import sqlite3

DB = "/srv/studycheck/runtime/data/review_results.sqlite3"
TARGET = "Codex课程完整实施手册_V11_第1周_自由安排_20261025-b0fb59c373"
conn = sqlite3.connect(f"file:{DB}?mode=ro", uri=True)
conn.row_factory = sqlite3.Row
profiles = conn.execute("SELECT student_name, school_name, snapshot_json, updated_at FROM student_cloud_profiles").fetchall()
out = []
for profile in profiles:
    snapshot = json.loads(profile["snapshot_json"] or "{}")
    courses = (snapshot.get("progress") or {}).get("courses") or {}
    for course in courses.values():
        if not isinstance(course, dict) or TARGET not in str(course.get("markdown_path") or ""):
            continue
        raw = course.get("items") or {}
        items = list(raw.values()) if isinstance(raw, dict) else raw if isinstance(raw, list) else []
        items = [item for item in items if isinstance(item, dict)]
        required = [item for item in items if 1 <= int(item.get("video_number") or item.get("index") or 0) <= 121]
        extra = [item for item in items if item not in required]
        completed = [int(item.get("video_number") or item.get("index") or 0) for item in required if item.get("completed")]
        homework = [int(item.get("video_number") or item.get("index") or 0) for item in required if item.get("homework_status") == "completed"]
        saved = [int(item.get("video_number") or item.get("index") or 0) for item in required if item.get("homework_status") in ("completed", "in_progress")]
        submission_count = conn.execute(
            "SELECT COUNT(*) FROM submissions WHERE student_name=? AND school_name=? AND assignment_key IN "
            "(SELECT DISTINCT assignment_key FROM review_results WHERE assignment_name=?)",
            (profile["student_name"], profile["school_name"], TARGET),
        ).fetchone()[0]
        out.append({
            "student": profile["student_name"],
            "school": profile["school_name"],
            "course_items": len(items), "required_items": len(required), "extra_items": len(extra),
            "completed_video_numbers": completed,
            "homework_completed_numbers": homework,
            "homework_saved_numbers": saved,
            "submission_count": submission_count,
            "synced_at": profile["updated_at"],
            "sample_keys": sorted(required[0].keys()) if required else [],
        })
print(json.dumps(out, ensure_ascii=False, indent=2))
conn.close()
