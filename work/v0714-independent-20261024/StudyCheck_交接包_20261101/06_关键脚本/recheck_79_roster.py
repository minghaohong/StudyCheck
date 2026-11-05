"""Read-only re-verification of the 79-person roster against raw sources.

Cross-checks 课程选择.xlsx (enrollment), 视频自学进度统计表.xlsx (self-report)
and 课程谱系映射.json (generated manifest). Emits one row per enrolled student
plus explicit anomaly findings. Writes nothing back to any source.
"""

from __future__ import annotations

import json
import re
import zipfile
from collections import Counter, defaultdict
from pathlib import Path

import openpyxl
import openpyxl.reader.excel as excel_reader

ROOT = Path(r"C:\Users\hong2\Documents\ChatGPT\学习实验平台开发\work\v0714-independent-20261024\04_测试与联调")
SRC = ROOT / "源数据备份_20261101"
MANIFEST = ROOT / "续学MD_候选_20261101" / "课程谱系映射.json"
SCHOOL_ALIASES = {"广航": "广州航海学院", "新华": "广州新华学院", "广理": "广州理工学院", "佛大": "佛山大学"}


def load(path: Path, sheet: int = 0):
    previous = excel_reader.apply_stylesheet
    excel_reader.apply_stylesheet = lambda archive, workbook: None
    try:
        wb = openpyxl.load_workbook(path, read_only=True, data_only=True)
        rows = [list(r) for r in wb.worksheets[sheet].values]
        wb.close()
        return rows
    finally:
        excel_reader.apply_stylesheet = previous


def norm_school(value: str) -> str:
    """Normalize a school cell. Keeps the raw text for anomaly reporting."""
    text = str(value or "").strip()
    stripped = re.sub(r"^[^一-鿿]+", "", text)  # drop leading stray marks like '%'
    stripped = stripped.strip()
    return SCHOOL_ALIASES.get(stripped, stripped)


selection = load(SRC / "课程选择.xlsx")
report = load(SRC / "视频自学进度统计表.xlsx")
manifest = json.loads(MANIFEST.read_text(encoding="utf-8"))

roster = []
for row in selection[1:]:
    if not row or not row[0] or not str(row[0]).strip():
        continue
    roster.append({"student_id": str(row[0]).strip(), "school_raw": str(row[1] or "").strip(),
                   "school": norm_school(row[1]), "name": str(row[2] or "").strip()})

report_rows = []
for i, row in enumerate(report[1:], start=1):
    if not row or (not row[1] and not row[2] if len(row) > 2 else not row[1]):
        continue
    raw_school = str(row[0] or "").strip()
    report_rows.append({"row": i, "school_raw": raw_school, "school": norm_school(raw_school),
                        "name": str(row[1] or "").strip(),
                        "remark": str(row[2] or "").strip() if len(row) > 2 else ""})

roster_keys = {(r["school"], r["name"]): r for r in roster}
report_keys = defaultdict(list)
for r in report_rows:
    report_keys[(r["school"], r["name"])].append(r)

findings = []
report_used = set()
rows_out = []

for s in manifest["students"]:
    key = (s["school"], s["name"])
    enr = roster_keys.get(key)
    rep = report_keys.get(key, [])
    for r in rep:
        report_used.add(r["row"])
    if enr is None:
        findings.append(f"MANIFEST_NOT_IN_ROSTER: {s['student_id']} {s['school']} {s['name']}")
    elif enr["student_id"] != s["student_id"]:
        findings.append(f"ID_MISMATCH: manifest={s['student_id']} roster={enr['student_id']} {s['name']}")
    if len(rep) > 1:
        findings.append(f"DUPLICATE_REPORT_ROWS: {s['name']} {s['school']} rows={[r['row'] for r in rep]}")
    rep_remark = rep[0]["remark"] if rep else ""
    if (s.get("source_remark") or "") != rep_remark:
        findings.append(f"REMARK_MISMATCH: {s['student_id']} {s['name']} manifest={s.get('source_remark')!r} report={rep_remark!r}")
    if rep and rep[0]["school_raw"] != rep[0]["school"]:
        findings.append(f"REPORT_SCHOOL_TYPO: row{rep[0]['row']} raw={rep[0]['school_raw']!r} normalized={rep[0]['school']!r} -> {s['student_id']} {s['name']}")
    if not rep:
        findings.append(f"NO_REPORT_ROW: {s['student_id']} {s['school']} {s['name']} (remark shown as 未填写)")

    episodes = s["episodes"]
    keys = [e["key"] for e in episodes]
    dup = [k for k, c in Counter(keys).items() if c > 1]
    if dup:
        findings.append(f"DUPLICATE_EPISODE_KEY: {s['student_id']} {s['name']} {dup[:5]}")
    if len(keys) != s["target_count"]:
        findings.append(f"TARGET_COUNT_MISMATCH: {s['student_id']} {s['name']} episodes={len(keys)} target_count={s['target_count']}")
    baseline_keys = [e["key"] for e in episodes if e.get("baseline_source")]
    if len(baseline_keys) != s["baseline_count"]:
        findings.append(f"BASELINE_COUNT_MISMATCH: {s['student_id']} {s['name']} marked={len(baseline_keys)} baseline_count={s['baseline_count']}")
    remaining_keys = [e["key"] for e in episodes if e.get("remaining")]
    if len(remaining_keys) != s["remaining_count"]:
        findings.append(f"REMAINING_COUNT_MISMATCH: {s['student_id']} {s['name']} marked={len(remaining_keys)} remaining_count={s['remaining_count']}")
    if s["target_count"] != s["baseline_count"] + s["remaining_count"]:
        findings.append(f"COUNTS_DONT_ADD_UP: {s['student_id']} {s['name']}")
    if any(e.get("baseline_source") and e.get("remaining") for e in episodes):
        findings.append(f"EPISODE_BOTH_BASELINE_AND_REMAINING: {s['student_id']} {s['name']}")

    days = Counter(e.get("day") or "" for e in episodes)
    bvs = Counter(e["key"].split(":")[0] for e in episodes)
    rows_out.append({
        "student_id": s["student_id"], "name": s["name"], "school": s["school"],
        "school_raw_in_report": rep[0]["school_raw"] if rep else None,
        "group": s["group"], "target": s["target_count"], "baseline": s["baseline_count"],
        "remaining": s["remaining_count"], "candidate_status": s["candidate_status"],
        "basis": s.get("basis"), "review_required": s["review_required"],
        "source_remark": s.get("source_remark"), "issues": s["issues"],
        "days": dict(days), "bvs": dict(bvs),
    })

for r in report_rows:
    if r["row"] not in report_used:
        same_name = [e for e in roster if e["name"] == r["name"]]
        findings.append(
            f"REPORT_ROW_UNMATCHED: row{r['row']} {r['school_raw']!r}({r['school']}) {r['name']} remark={r['remark']!r}"
            + (f" | SAME_NAME_IN_ROSTER: {[(e['student_id'], e['school']) for e in same_name]}" if same_name else " | not in roster at all"))

group_counts = Counter(r["group"] for r in rows_out)
school_counts = Counter(r["school"] for r in rows_out)
status_counts = Counter(r["candidate_status"] for r in rows_out)
print(json.dumps({
    "roster_count": len(roster),
    "report_row_count": len(report_rows),
    "manifest_count": len(manifest["students"]),
    "group_counts": dict(group_counts),
    "school_counts": dict(school_counts),
    "candidate_status_counts": dict(status_counts),
    "target_total": sum(r["target"] for r in rows_out),
    "baseline_total": sum(r["baseline"] for r in rows_out),
    "remaining_total": sum(r["remaining"] for r in rows_out),
    "finding_count": len(findings),
}, ensure_ascii=False, indent=2))
print("\n--- FINDINGS ---")
for f in findings:
    print(f)

out = ROOT / "续学MD_候选_20261101" / "79人核对结果_20261101.json"
out.write_text(json.dumps({"summary": {
    "roster_count": len(roster), "report_row_count": len(report_rows),
    "manifest_count": len(manifest["students"]), "group_counts": dict(group_counts),
    "school_counts": dict(school_counts), "candidate_status_counts": dict(status_counts),
    "target_total": sum(r["target"] for r in rows_out),
    "baseline_total": sum(r["baseline"] for r in rows_out),
    "remaining_total": sum(r["remaining"] for r in rows_out),
}, "findings": findings, "rows": rows_out}, ensure_ascii=False, indent=2), encoding="utf-8")
print(f"\nwrote {out}")
