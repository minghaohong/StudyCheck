"""Offline acceptance checks for the calibrated 91-person lineage."""

from __future__ import annotations

import csv
import importlib.util
import json
import re
import sys
from pathlib import Path


manifest_path, csv_path, module_path = map(Path, sys.argv[1:4])


def number(value: str) -> int:
    return int(float(re.search(r"\d+(?:\.\d+)?", str(value)).group(0)))


spec = importlib.util.spec_from_file_location("candidate_course_lineage", module_path)
module = importlib.util.module_from_spec(spec)
assert spec.loader
spec.loader.exec_module(module)
manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
rows = list(csv.DictReader(csv_path.read_text(encoding="utf-8-sig").splitlines()))
expected = {(row["学校"].strip(), row["姓名"].strip()): row for row in rows}
actual = {(row["school"], row["name"]): row for row in manifest["students"]}

assert len(expected) == len(actual) == 91
assert set(expected) == set(actual)
assert len({row["student_id"] for row in actual.values()}) == 91
assert sum(row["group"] == "产品经理学习小组" for row in actual.values()) == 12

for identity, csv_row in expected.items():
    student = actual[identity]
    result = module.summarize_student_lineage(student, {}, [])
    completed = number(csv_row["已完成提交数"])
    target = number(csv_row["总共要完成"])
    assert result["target_video_count"] == target, (identity, result, target)
    assert result["recognized_unique_count"] >= completed, (identity, result, completed)
    assert result["report_calibration_count"] == completed, (identity, result, completed)

print(json.dumps({"ok": True, "people": 91, "product_manager": 12, "csv_floor_total": sum(number(r["已完成提交数"]) for r in rows), "target_total": sum(number(r["总共要完成"]) for r in rows)}, ensure_ascii=False))
