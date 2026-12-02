"""Merge the 2026-11-06 report into the personal lineage manifest."""

from __future__ import annotations

import csv
import hashlib
import json
import re
import sys
from pathlib import Path


manifest_path, csv_path, output_path = map(Path, sys.argv[1:4])


def number(value: str) -> int:
    match = re.search(r"\d+(?:\.\d+)?", str(value or ""))
    if not match:
        raise ValueError(f"missing number: {value!r}")
    return int(float(match.group(0)))


manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
raw_csv = csv_path.read_bytes()
rows = list(csv.DictReader(raw_csv.decode("utf-8-sig").splitlines()))
report = {
    (row["学校"].strip(), row["姓名"].strip()): {
        "group": row["方向"].strip(),
        "completed": number(row["已完成提交数"]),
        "target": number(row["总共要完成"]),
    }
    for row in rows
}

students = manifest["students"]
by_identity = {(row["school"].strip(), row["name"].strip()): row for row in students}
added = []
for index, (identity, item) in enumerate(sorted(report.items()), start=1):
    student = by_identity.get(identity)
    if student is None:
        school, name = identity
        digest = hashlib.sha256(f"{school}\0{name}".encode("utf-8")).hexdigest()[:12]
        student_id = f"PM-{index:03d}"
        episodes = [
            {
                "key": f"REPORT-{digest}:P{episode}",
                "url": "",
                "day": f"day{((episode - 1) // 10) + 1:02d}",
                "baseline_source": "",
                "remaining": episode > item["completed"],
            }
            for episode in range(1, item["target"] + 1)
        ]
        student = {
            "student_id": student_id,
            "name": name,
            "school": school,
            "group": item["group"],
            "lineage_id": f"{student_id}:{digest}",
            "original_md": "",
            "continuation_md": "",
            "candidate_status": "report_only",
            "source_remark": "2026-11-06综合统计表纳入个人链",
            "basis": "teacher_report_calibration",
            "target_count": item["target"],
            "baseline_count": item["completed"],
            "remaining_count": item["target"] - item["completed"],
            "review_required": False,
            "issues": ["尚无逐集URL映射；当前按统计作业槽接续"],
            "course_override": None,
            "course_order_override": None,
            "sheet_baseline_credit": None,
            "episodes": episodes,
        }
        students.append(student)
        by_identity[identity] = student
        added.append(identity)
    if len(student.get("episodes") or []) != item["target"]:
        raise ValueError(f"target mismatch for {identity}: manifest={len(student.get('episodes') or [])}, csv={item['target']}")
    student["group"] = item["group"]
    student["sheet_baseline_credit"] = {
        "count": item["completed"],
        "evidence": "2026-11-06视频作业完成统计；作为冻结校准下限，实时证据可继续增长",
    }

if len(report) != 91 or len(students) != 91:
    raise ValueError(f"unexpected counts: report={len(report)}, manifest={len(students)}")

manifest["report_calibration"] = {
    "source_file": csv_path.name,
    "source_sha256": hashlib.sha256(raw_csv).hexdigest(),
    "snapshot_date": "2026-11-06",
    "rule": "recognized progress is never lower than the frozen report count; later evidence continues to grow",
    "people": len(report),
    "added_to_lineage": len(added),
}
output_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
print(json.dumps({"people": len(students), "added": added}, ensure_ascii=False))
