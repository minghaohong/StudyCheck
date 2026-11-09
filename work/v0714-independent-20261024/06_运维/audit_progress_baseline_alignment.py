import json
import sqlite3
import sys
from pathlib import Path


if len(sys.argv) != 2:
    raise SystemExit("usage: audit_progress_baseline_alignment.py BASELINE_JSON")

baseline_path = Path(sys.argv[1])
manifest_path = Path("/srv/studycheck/runtime/data/personal_episode_lineage.json")
accounts_path = Path("/srv/studycheck/runtime/data/accounts.sqlite3")
reviews_path = Path("/srv/studycheck/runtime/data/review_results.sqlite3")

baseline = json.loads(baseline_path.read_text(encoding="utf-8"))
manifest = json.loads(manifest_path.read_text(encoding="utf-8"))

baseline_ids = {
    (str(row.get("school_name") or "").strip(), str(row.get("student_name") or "").strip())
    for row in baseline.get("students", [])
}
manifest_ids = {
    (str(row.get("school") or "").strip(), str(row.get("name") or "").strip())
    for row in manifest.get("students", [])
}

accounts = sqlite3.connect(f"file:{accounts_path}?mode=ro", uri=True)
account_ids = {
    (str(row[0] or "").strip(), str(row[1] or "").strip())
    for row in accounts.execute(
        "SELECT school_name, student_name FROM accounts_profile WHERE role='student'"
    )
}
accounts.close()

reviews = sqlite3.connect(f"file:{reviews_path}?mode=ro", uri=True)
review_columns = [row[1] for row in reviews.execute("PRAGMA table_info(review_results)")]
personal_rows = reviews.execute(
    "SELECT COUNT(*), COUNT(DISTINCT school_name || char(31) || student_name) "
    "FROM review_results WHERE assignment_name LIKE '%逐集个人作业%'"
).fetchone()
reviews.close()

print(json.dumps({
    "baseline_students": len(baseline_ids),
    "manifest_students": len(manifest_ids),
    "account_students": len(account_ids),
    "baseline_missing_manifest": sorted(baseline_ids - manifest_ids),
    "manifest_missing_baseline": sorted(manifest_ids - baseline_ids),
    "baseline_missing_accounts": sorted(baseline_ids - account_ids),
    "personal_review_rows": personal_rows[0],
    "personal_review_students": personal_rows[1],
    "review_columns": review_columns,
}, ensure_ascii=False, indent=2))
