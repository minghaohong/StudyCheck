"""Read-only reconciliation of the 91-person CSV and the 62-person workbook."""

from __future__ import annotations

import csv
import json
import re
import sys
from pathlib import Path

import openpyxl


if len(sys.argv) != 3:
    raise SystemExit("usage: audit_csv_against_progress_baseline.py CSV XLSX")

csv_path = Path(sys.argv[1])
xlsx_path = Path(sys.argv[2])


def number(text, prefix):
    value = str(text or "").strip()
    if not value.startswith(prefix):
        raise ValueError(f"expected {prefix!r}: {value!r}")
    value = value[len(prefix):].strip().rstrip("%")
    parsed = float(value)
    return int(parsed) if parsed.is_integer() else parsed


csv_rows = []
with csv_path.open("r", encoding="utf-8-sig", newline="") as handle:
    reader = csv.DictReader(handle)
    expected_headers = ["学校", "姓名", "方向", "已完成提交数", "总共要完成", "完成率(%)"]
    if reader.fieldnames != expected_headers:
        raise SystemExit(f"unexpected CSV headers: {reader.fieldnames}")
    for line_number, row in enumerate(reader, start=2):
        school = str(row["学校"] or "").strip()
        name = str(row["姓名"] or "").strip()
        completed = number(row["已完成提交数"], "累计完成：")
        total = number(row["总共要完成"], "总共要完成：")
        rate = number(row["完成率(%)"], "完成率：")
        calculated = round(100 * completed / total, 1) if total else 0.0
        csv_rows.append({
            "line": line_number, "school": school, "name": name,
            "direction": str(row["方向"] or "").strip(),
            "completed": completed, "total": total, "rate": rate,
            "calculated_rate": calculated,
            "rate_ok": abs(float(rate) - calculated) < 0.051,
        })

workbook = openpyxl.load_workbook(xlsx_path, data_only=True, read_only=True)
sheet = workbook["进度统计"]
xlsx_rows = []
for row_number, values in enumerate(sheet.iter_rows(min_row=2, values_only=True), start=2):
    school = str(values[0] or "").strip()
    name = str(values[1] or "").strip()
    if not school and not name:
        continue
    def cell_number(value, default=0):
        if value is None:
            return default
        parsed = float(str(value).strip())
        return int(parsed) if parsed.is_integer() else parsed
    watched = cell_number(values[3])
    submitted = cell_number(values[4])
    xlsx_rows.append({
        "row": row_number, "school": school, "name": name,
        "total": cell_number(values[2]), "watched": watched, "submitted": submitted,
        "expected_cumulative": max(watched, submitted),
    })


def keyed(rows):
    result = {}
    duplicates = []
    for row in rows:
        key = (row["school"], row["name"])
        if key in result:
            duplicates.append(key)
        result[key] = row
    return result, sorted(set(duplicates))


csv_by_id, csv_duplicates = keyed(csv_rows)
xlsx_by_id, xlsx_duplicates = keyed(xlsx_rows)
overlap = sorted(csv_by_id.keys() & xlsx_by_id.keys())
only_csv = sorted(csv_by_id.keys() - xlsx_by_id.keys())
only_xlsx = sorted(xlsx_by_id.keys() - csv_by_id.keys())

total_diffs = []
completed_diffs = []
for identity in overlap:
    current = csv_by_id[identity]
    baseline = xlsx_by_id[identity]
    if current["total"] != baseline["total"]:
        total_diffs.append({"identity": identity, "xlsx": baseline["total"], "csv": current["total"]})
    if current["completed"] != baseline["expected_cumulative"]:
        completed_diffs.append({
            "identity": identity,
            "xlsx_watched": baseline["watched"],
            "xlsx_submitted": baseline["submitted"],
            "xlsx_expected_max": baseline["expected_cumulative"],
            "csv_completed": current["completed"],
            "delta": current["completed"] - baseline["expected_cumulative"],
        })

direction_counts = {}
for row in csv_rows:
    direction_counts[row["direction"]] = direction_counts.get(row["direction"], 0) + 1

print(json.dumps({
    "csv_rows": len(csv_rows),
    "xlsx_rows": len(xlsx_rows),
    "csv_duplicates": csv_duplicates,
    "xlsx_duplicates": xlsx_duplicates,
    "invalid_rate_rows": [row for row in csv_rows if not row["rate_ok"]],
    "direction_counts": direction_counts,
    "overlap": len(overlap),
    "only_csv_count": len(only_csv),
    "only_csv": only_csv,
    "only_xlsx_count": len(only_xlsx),
    "only_xlsx": only_xlsx,
    "total_diff_count": len(total_diffs),
    "total_diffs": total_diffs,
    "completed_diff_count": len(completed_diffs),
    "completed_diffs": completed_diffs,
    "csv_totals": {
        "completed": sum(float(row["completed"]) for row in csv_rows),
        "target": sum(float(row["total"]) for row in csv_rows),
    },
}, ensure_ascii=False, indent=2))
