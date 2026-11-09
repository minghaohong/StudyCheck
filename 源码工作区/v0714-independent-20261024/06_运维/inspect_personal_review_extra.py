import json
import sqlite3


db = sqlite3.connect("file:/srv/studycheck/runtime/data/review_results.sqlite3?mode=ro", uri=True)
db.row_factory = sqlite3.Row
rows = db.execute(
    "SELECT id, school_name, student_name, assignment_name, learning_day_key, checked_at, extra_json "
    "FROM review_results WHERE assignment_name LIKE '%逐集个人作业%' "
    "ORDER BY checked_at DESC, id DESC LIMIT 30"
).fetchall()
for row in rows:
    try:
        extra = json.loads(row["extra_json"] or "{}")
    except ValueError:
        extra = {"invalid_json": True}
    marker = extra.get("progress_marker") if isinstance(extra, dict) else None
    answers = extra.get("answers") if isinstance(extra, dict) else None
    print(json.dumps({
        "id": row["id"], "student": row["student_name"], "checked_at": row["checked_at"],
        "day": row["learning_day_key"], "extra_keys": sorted(extra.keys()) if isinstance(extra, dict) else [],
        "marker": marker,
        "answer_keys": list(answers.keys()) if isinstance(answers, dict) else [],
    }, ensure_ascii=False))
db.close()

db = sqlite3.connect("file:/srv/studycheck/runtime/data/review_results.sqlite3?mode=ro", uri=True)
db.row_factory = sqlite3.Row
for review_id in (1521, 1239, 1127, 1528):
    row = db.execute("SELECT id, extra_json FROM review_results WHERE id=?", (review_id,)).fetchone()
    extra = json.loads(row["extra_json"] or "{}")
    print("DETAIL", review_id, json.dumps({
        "progress_marker": extra.get("progress_marker"),
        "evidence": extra.get("evidence"),
        "answer_window_evidence": extra.get("answer_window_evidence"),
        "answers": extra.get("answers"),
        "self_check": extra.get("self_check"),
    }, ensure_ascii=False)[:12000])
db.close()
