"""Read-only audit of the user-provided V11 free-arrangement roster."""
import json
import os
import sqlite3

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "homework_web.settings")
import django  # noqa: E402
django.setup()

from django.conf import settings  # noqa: E402
from accounts.models import Profile  # noqa: E402
from dashboard.models import StudentGroup  # noqa: E402

ROSTER = [
    ("涂培杰", "26集成电路"), ("龙静怡", "26电子商务"),
    ("许炜昊", "25电气"), ("李洁梅", "26网工"),
    ("张智文", "26通信"), ("郭自玺", "26软工"),
    ("陈淑舟", "26计科"), ("吕雨书", "26计科"),
    ("樊浩轩", "26电气"), ("吴奕枫", "26电子"),
    ("廖晓熙", "26智能制造"), ("李宇航", "26电气"),
    ("萧诗琪", "26通信"), ("梁文铨", "26信"),
]
TARGET = "Codex课程完整实施手册_V11_第1周_自由安排_20261025-b0fb59c373"
conn = sqlite3.connect(f"file:{settings.REVIEW_DATABASE_PATH}?mode=ro", uri=True)
conn.row_factory = sqlite3.Row
out = []
for name, cohort in ROSTER:
    clouds = conn.execute("SELECT school_name, snapshot_json, updated_at FROM student_cloud_profiles WHERE student_name=?", (name,)).fetchall()
    reviews = conn.execute("SELECT school_name, COUNT(*) AS n FROM submissions WHERE student_name=? AND assignment_key IN "
                           "(SELECT assignment_key FROM review_results WHERE assignment_name=?) GROUP BY school_name",
                           (name, TARGET)).fetchall()
    profiles = Profile.objects.filter(student_name=name, role=Profile.Role.STUDENT)
    out.append({
        "student_name": name,
        "cohort": cohort,
        "cloud_schools": [row["school_name"] for row in clouds],
        "cloud_v11_courses": [sum(TARGET in str(course.get("markdown_path") or "") for course in
                                  ((json.loads(row["snapshot_json"] or "{}").get("progress") or {}).get("courses") or {}).values()
                                  if isinstance(course, dict)) for row in clouds],
        "review_schools": [dict(row) for row in reviews],
        "teacher_profiles": [{"school_name": p.school_name, "id": p.pk} for p in profiles],
        "groups": list(StudentGroup.objects.filter(members__student_name=name).values_list("name", flat=True)),
    })
print(json.dumps(out, ensure_ascii=False, indent=2))
conn.close()
