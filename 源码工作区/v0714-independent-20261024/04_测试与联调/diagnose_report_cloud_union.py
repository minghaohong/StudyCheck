"""Read-only diagnostic: how the self-report and cloud baselines relate per student."""

from __future__ import annotations

import json
import sqlite3
import sys
from pathlib import Path

ROOT = Path(r"C:\Users\hong2\Documents\ChatGPT\学习实验平台开发\work\v0714-independent-20261024\04_测试与联调")
sys.path.insert(0, str(ROOT))
from build_continuation_md import (SOURCE_ZIP, cloud_completed, course_labels,  # noqa: E402
                                   explicit_selection, load_xlsx_rows, parse_old_md, SCHOOL_ALIASES)
import zipfile

SRC = ROOT / "源数据备份_20261101"
roster = {str(r[0]).strip(): (str(r[2]).strip(), SCHOOL_ALIASES.get(str(r[1]).strip(), str(r[1]).strip()))
          for r in load_xlsx_rows(SRC / "课程选择.xlsx")[1:] if r[0] and r[2]}
reports = {(str(r[0] or "").strip().lstrip("%"), str(r[1] or "").strip()): str(r[2] or "").strip()
           for r in load_xlsx_rows(SRC / "视频自学进度统计表.xlsx")[1:] if r[1]}
db = sqlite3.connect(f"file:{(ROOT / 'studycheck-lineage-review-final-20261101.sqlite3').as_posix()}?mode=ro", uri=True)

rows = []
with zipfile.ZipFile(SRC / "个人作业MD汇总_逐集版_20261030.zip") as archive:
    for filename in [n for n in archive.namelist() if n.startswith("01_学生个人MD/") and n.endswith(".md")]:
        ident = Path(filename).name.split("_", 1)[0]
        name, school = roster[ident]
        items = parse_old_md(archive.read(filename).decode("utf-8-sig"))
        remark = reports.get((school, name), "")
        by_report, issues = explicit_selection(remark, items, course_labels(archive.read(filename).decode("utf-8-sig"), items))
        by_cloud = cloud_completed(db, name, school, items)
        rows.append({
            "student_id": ident, "name": name,
            "report": len(by_report), "cloud": len(by_cloud),
            "overlap": len(by_report & by_cloud),
            "cloud_only": len(by_cloud - by_report),
            "report_only": len(by_report - by_cloud),
            "union": len(by_report | by_cloud),
            "current": len(by_report) if by_report else len(by_cloud),
            "remark": remark, "issues": issues,
        })
db.close()

print(f"{'ID':10s} {'姓名':8s} {'自报':>4s} {'云端':>4s} {'交集':>4s} {'仅云':>4s} {'并集':>4s} {'现行':>4s} {'差额':>4s}  备注")
for r in sorted(rows, key=lambda x: -x["cloud_only"]):
    delta = r["union"] - r["current"]
    if r["cloud_only"] or r["report_only"]:
        print(f"{r['student_id']:10s} {r['name']:8s} {r['report']:4d} {r['cloud']:4d} {r['overlap']:4d} "
              f"{r['cloud_only']:4d} {r['union']:4d} {r['current']:4d} {delta:+4d}  {r['remark'][:30]!r}")
print("\n--- 汇总 ---")
print(json.dumps({
    "students": len(rows),
    "current_baseline_total": sum(r["current"] for r in rows),
    "union_baseline_total": sum(r["union"] for r in rows),
    "cloud_only_total": sum(r["cloud_only"] for r in rows),
    "students_with_cloud_only": sum(1 for r in rows if r["cloud_only"]),
    "students_with_report_only": sum(1 for r in rows if r["report_only"]),
    "students_with_both": sum(1 for r in rows if r["report"] and r["cloud"]),
}, ensure_ascii=False, indent=2))
