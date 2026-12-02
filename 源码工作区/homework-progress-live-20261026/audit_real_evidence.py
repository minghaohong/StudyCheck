"""Read-only audit of V11 submission evidence on the live receiver database."""
import json
import re
import sqlite3

DB = "/srv/studycheck/runtime/data/review_results.sqlite3"
conn = sqlite3.connect(f"file:{DB}?mode=ro", uri=True)
conn.row_factory = sqlite3.Row
rows = conn.execute(
    "SELECT id, student_name, assignment_name, extra_json FROM review_results "
    "WHERE assignment_name LIKE '%V11%自由安排%' ORDER BY id"
).fetchall()
for row in rows:
    extra = json.loads(row["extra_json"] or "{}")
    evidence = extra.get("evidence") or {}
    review_lines = evidence.get("review_evidence") or []
    cards = sorted({match.upper() for line in review_lines for match in re.findall(r"(?<![A-Za-z0-9])L\d{3}(?!\d)", str(line), re.I)})
    counts = re.findall(r"本次提交视频数量为\s*(\d+)", "\n".join(map(str, review_lines)))
    print(json.dumps({
        "review_id": row["id"],
        "student": row["student_name"],
        "assignment": row["assignment_name"],
        "mentioned_cards": cards,
        "declared_counts": counts,
        "sample_files": evidence.get("sample_files"),
        "completed_questions": evidence.get("completed_questions"),
        "review_evidence": review_lines,
        "attachment_count": conn.execute("SELECT COUNT(*) FROM review_attachments WHERE review_result_id=?", (row["id"],)).fetchone()[0],
    }, ensure_ascii=False))
conn.close()
