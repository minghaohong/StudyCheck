"""Convert the supplied progress workbook into a validated backend baseline JSON."""

from __future__ import annotations

import hashlib
import json
import sys
from datetime import datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path
from zoneinfo import ZoneInfo

import openpyxl


if len(sys.argv) != 3:
    raise SystemExit("usage: build_progress_baseline.py INPUT_XLSX OUTPUT_JSON")

source = Path(sys.argv[1]).resolve()
output = Path(sys.argv[2]).resolve()
workbook = openpyxl.load_workbook(source, data_only=True, read_only=True)
if workbook.sheetnames != ["进度统计"]:
    raise SystemExit(f"unexpected sheets: {workbook.sheetnames}")
sheet = workbook["进度统计"]

expected = ["学校", "姓名", "视频总数", "视频观看进度", "作业提交进度"]
headers = [str(sheet.cell(1, column).value or "").strip() for column in range(1, 6)]
if headers != expected:
    raise SystemExit(f"unexpected headers: {headers}")

students = []
seen = set()


def numeric(value, row_number, label, *, allow_blank=False):
    if value is None and allow_blank:
        return None
    if isinstance(value, bool):
        raise SystemExit(f"row {row_number}: invalid {label} {value!r}")
    try:
        number = Decimal(str(value).strip())
    except (InvalidOperation, ValueError):
        raise SystemExit(f"row {row_number}: invalid {label} {value!r}") from None
    if not number.is_finite():
        raise SystemExit(f"row {row_number}: invalid {label} {value!r}")
    return int(number) if number == number.to_integral_value() else float(number)


for row_number, values in enumerate(sheet.iter_rows(min_row=2, values_only=True), start=2):
    school = str(values[0] or "").strip()
    name = str(values[1] or "").strip()
    if not school and not name:
        continue
    if not school or not name:
        raise SystemExit(f"row {row_number}: school/name is incomplete")
    identity = (school, name)
    if identity in seen:
        raise SystemExit(f"row {row_number}: duplicate identity {identity}")
    seen.add(identity)

    total = numeric(values[2], row_number, "video total")
    watched = numeric(values[3], row_number, "watched progress")
    submitted = numeric(values[4], row_number, "assignment progress", allow_blank=True)
    if total <= 0:
        raise SystemExit(f"row {row_number}: invalid video total {total!r}")
    if watched < 0:
        raise SystemExit(f"row {row_number}: invalid watched progress {watched!r}")
    if submitted is None:
        submitted = 0
        submitted_source = "blank_treated_as_zero"
    elif submitted >= 0:
        submitted_source = "workbook_value"
    else:
        raise SystemExit(f"row {row_number}: invalid assignment progress {submitted!r}")

    students.append({
        "school_name": school,
        "student_name": name,
        "video_total": total,
        "video_progress": watched,
        "assignment_progress": submitted,
        "assignment_progress_source": submitted_source,
        "source_row": row_number,
    })

source_modified = datetime.fromtimestamp(source.stat().st_mtime, tz=ZoneInfo("Asia/Hong_Kong"))
payload = {
    "schema": 1,
    "rule": "current_assignment_progress = baseline_assignment_progress + distinct_new_homework_units_after_cutoff",
    "source_file": source.name,
    "source_sha256": hashlib.sha256(source.read_bytes()).hexdigest(),
    "source_modified_at": source_modified.isoformat(timespec="seconds"),
    "increment_cutoff_at": source_modified.astimezone(ZoneInfo("UTC")).isoformat(timespec="seconds"),
    "dedupe_policy": "all answer_window_evidence video_ids; legacy batches use submitted episode range; otherwise one review_results row",
    "students": students,
}
output.parent.mkdir(parents=True, exist_ok=True)
output.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
print(json.dumps({
    "ok": True,
    "output": str(output),
    "students": len(students),
    "cutoff": payload["increment_cutoff_at"],
    "sha256": payload["source_sha256"],
}, ensure_ascii=False))
