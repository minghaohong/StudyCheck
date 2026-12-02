"""Read-only audit of synchronized V11 per-video profile fields."""
import hashlib
import json
import sqlite3

DB = "/srv/studycheck/runtime/data/review_results.sqlite3"
conn = sqlite3.connect(f"file:{DB}?mode=ro", uri=True)
conn.row_factory = sqlite3.Row
rows = conn.execute("SELECT student_name, school_name, snapshot_json, updated_at FROM student_cloud_profiles").fetchall()
matched = []
course_titles = {}
snapshot_shapes = {}
for row in rows:
    try:
        snapshot = json.loads(row["snapshot_json"] or "{}")
    except ValueError:
        continue
    progress = snapshot.get("progress") or {}
    courses = progress.get("courses") or {}
    shape = ",".join(sorted(snapshot.keys()))
    snapshot_shapes[shape] = snapshot_shapes.get(shape, 0) + 1
    for key, course in courses.items():
        if not isinstance(course, dict):
            continue
        name = str(course.get("title") or course.get("markdown_path") or "")
        course_titles[name[:100]] = course_titles.get(name[:100], 0) + 1
        md_path = str(course.get("markdown_path") or "")
        if "V11" not in name and "V11" not in md_path:
            continue
        items_raw = course.get("items") or {}
        items = list(items_raw.values()) if isinstance(items_raw, dict) else items_raw if isinstance(items_raw, list) else []
        items = [item for item in items if isinstance(item, dict)]
        sample = next((item for item in items if item.get("completed") or item.get("homework_status") != "not_started"), items[0] if items else {})
        matched.append({
            "student_key": hashlib.sha256((row["school_name"] + "/" + row["student_name"]).encode()).hexdigest()[:10],
            "course_title": str(course.get("title") or ""),
            "markdown_basename": md_path.replace("\\", "/").split("/")[-1],
            "course_item_count": len(items),
            "completed_count": sum(bool(item.get("completed")) for item in items),
            "homework_completed_count": sum(item.get("homework_status") == "completed" for item in items),
            "homework_started_count": sum(item.get("homework_status") in ("completed", "in_progress") for item in items),
            "sample": {key: sample.get(key) for key in ("id", "video_number", "index", "url", "title", "completed", "completed_at", "homework_status", "homework_updated_at", "watch_summary")},
            "synced_at": row["updated_at"],
        })
print(json.dumps({"total_profiles": len(rows), "snapshot_shapes": snapshot_shapes, "course_titles": course_titles, "matched_v11_profiles": len(matched), "matched": matched}, ensure_ascii=False, indent=2))
conn.close()
