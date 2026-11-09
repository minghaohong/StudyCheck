"""Read-only per-remark resolvability study for the 16 ambiguous students.

For each flagged student, prints the raw self-report remark, the episode layout
(day -> BV -> titles) of the original MD, what the generator currently selected,
and whether the remark can be pinned to specific episodes with certainty.
"""

from __future__ import annotations

import json
import re
import sys
from collections import defaultdict
from pathlib import Path

ROOT = Path(r"C:\Users\hong2\Documents\ChatGPT\学习实验平台开发\work\v0714-independent-20261024\04_测试与联调")
sys.path.insert(0, str(ROOT))
from build_continuation_md import parse_old_md, course_labels, explicit_selection  # noqa: E402

SRC = ROOT / "源数据备份_20261101"
MANIFEST = ROOT / "续学MD_候选_20261101" / "课程谱系映射.json"
ZIP_PATH = SRC / "个人作业MD汇总_逐集版_20261030.zip"

manifest = json.loads(MANIFEST.read_text(encoding="utf-8"))
flagged = [s for s in manifest["students"] if s["issues"]]

with __import__("zipfile").ZipFile(ZIP_PATH) as zf:
    names = zf.namelist()
    by_original = {}
    for s in manifest["students"]:
        match = [n for n in names if n.endswith(s["original_md"])]
        by_original[s["student_id"]] = match[0] if match else None

report_rows = {}
import openpyxl
import openpyxl.reader.excel as excel_reader
previous = excel_reader.apply_stylesheet
excel_reader.apply_stylesheet = lambda a, w: None
try:
    wb = openpyxl.load_workbook(SRC / "视频自学进度统计表.xlsx", read_only=True, data_only=True)
    for row in wb.worksheets[0].values:
        if row and row[1]:
            report_rows.setdefault((str(row[1]).strip(),), str(row[2] or "").strip())
    wb.close()
finally:
    excel_reader.apply_stylesheet = previous

out = []
for s in flagged:
    member = by_original[s["student_id"]]
    with __import__("zipfile").ZipFile(ZIP_PATH) as zf:
        text = zf.read(member).decode("utf-8")
    items = parse_old_md(text)
    labels = course_labels(text, items)
    by_day = defaultdict(list)
    by_bv = defaultdict(list)
    for it in items:
        by_day[it["day"]].append(it)
        by_bv[it["key"].split(":")[0]].append(it)
    selected, unresolved = explicit_selection(s.get("source_remark") or "", items, labels)
    marked = {e["key"] for e in s["episodes"] if e.get("baseline_source")}
    layout = []
    for day in sorted(by_day):
        group = defaultdict(list)
        for it in by_day[day]:
            group[it["key"].split(":")[0]].append(it)
        for bv in group:
            titles = [it["title"] for it in group[bv]]
            layout.append({"day": day, "bv": bv, "count": len(titles),
                           "label": labels.get(bv, ""), "titles": titles})
    out.append({
        "student_id": s["student_id"], "name": s["name"], "school": s["school"],
        "candidate_status": s["candidate_status"], "basis": s.get("basis"),
        "source_remark": s.get("source_remark"),
        "issues": s["issues"],
        "target_count": s["target_count"], "baseline_count": s["baseline_count"],
        "parser_selected": sorted(selected),
        "parser_unresolved": unresolved,
        "manifest_marked_baseline": sorted(marked),
        "selected_equals_marked": sorted(selected) == sorted(marked),
        "single_bv": len(by_bv) == 1,
        "bv_part_counts": {bv: len(v) for bv, v in by_bv.items()},
        "bv_labels": {bv: labels.get(bv, "") for bv in by_bv},
        "day_counts": {d: len(v) for d, v in sorted(by_day.items())},
        "layout": layout,
    })

path = ROOT / "续学MD_候选_20261101" / "16人歧义备注_可解析性分析_20261101.json"
path.write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
for r in out:
    print("=" * 90)
    print(f"{r['student_id']} {r['name']}（{r['school']}） status={r['candidate_status']} basis={r['basis']}")
    print(f"  备注: {r['source_remark']!r}")
    print(f"  issues: {r['issues']}")
    print(f"  target={r['target_count']} baseline={r['baseline_count']} single_bv={r['single_bv']}")
    print(f"  BV分集数: {r['bv_part_counts']}  标签: {r['bv_labels']}")
    print(f"  Day分布: {r['day_counts']}")
    print(f"  解析器选中{len(r['parser_selected'])}集, 映射基线{len(r['manifest_marked_baseline'])}集, 一致={r['selected_equals_marked']}")
    print(f"  未解析: {r['parser_unresolved']}")
    for lay in r["layout"]:
        t = lay["titles"]
        print(f"    [{lay['day']}] {lay['bv']} ({lay['label']}) x{lay['count']}: {t[0]}" + (f" … {t[-1]}" if len(t) > 1 else ""))
print(f"\nwrote {path}")
