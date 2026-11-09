"""对比「后端最新进度」与「汇报进度」，按教师口径定出每人的续学基线。

口径（教师 2026-11-02 指示）：
  1. 后端（student_cloud_profiles）有进度记录、且比《视频自学进度统计表》
     汇报的进度更新（走到更靠后的分集）→ 采用后端进度；
  2. 后端没有更新的部分 → 仍按汇报做。
因此逐门课取「汇报前缀」与「后端已完成集合」并集下的最远到达位置：
  实际实现 = 汇报集合 ∪ 后端集合（两者都是前缀型数据时即等价于取较新的一方）。
本脚本只做只读对比与报告，不生成 MD。
"""

from __future__ import annotations

import json
import sqlite3
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import build_continuation_md as B  # noqa: E402

ROOT = Path(__file__).resolve().parent
NEW_DB = ROOT / "studycheck-cloud-latest-20261102.sqlite3"
OLD_DB = ROOT / "studycheck-lineage-review-final-20261101.sqlite3"
OUT_JSON = ROOT / "cloud_progress_diff_20261102.json"
OUT_MD = ROOT / "后端进度对比_20261102.md"


def cloud_by_course(db: sqlite3.Connection, name: str, school: str, valid: set[str]) -> dict[str, set[str]]:
    """Completed episodes grouped by course key (BV uppercased)."""
    out: dict[str, set[str]] = {}
    for snapshot_text, in db.execute(
        "SELECT snapshot_json FROM student_cloud_profiles WHERE student_name=? AND school_name=?",
        (name, school),
    ):
        try:
            courses = (json.loads(snapshot_text or "{}").get("progress") or {}).get("courses") or {}
        except (ValueError, TypeError):
            continue
        for key, course in courses.items():
            if "逐集个人作业" not in key and "逐集个人作业" not in str(course.get("markdown_path") or ""):
                continue
            for item in (course.get("items") or {}).values():
                if not isinstance(item, dict) or item.get("completed") is not True:
                    continue
                try:
                    episode = B.video_key(str(item.get("url") or ""))
                except ValueError:
                    continue
                if episode in valid:
                    bv = episode.split(":")[0]
                    out.setdefault(bv, set()).add(episode)
    return out


def prefix_len(pages: set[str]) -> int:
    n = 0
    while f":P{n + 1}" in "".join(pages):
        n += 1
    return n


def far(course_set: set[str]) -> int:
    """Furthest page number reached in a single-BV set."""
    best = 0
    for key in course_set:
        try:
            best = max(best, int(key.split(":P")[1]))
        except (IndexError, ValueError):
            continue
    return best


def main() -> int:
    roster = {str(r[0]).strip(): (str(r[2]).strip(), B.SCHOOL_ALIASES.get(str(r[1]).strip(), str(r[1]).strip()))
              for r in B.load_xlsx_rows(B.SELECTION)[1:] if r[0] and r[2]}
    reports = {(str(r[0] or "").strip().lstrip("%"), str(r[1] or "").strip()): str(r[2] or "").strip()
               for r in B.load_xlsx_rows(B.REPORT)[1:] if r[1]}
    new = sqlite3.connect(f"file:{NEW_DB.as_posix()}?mode=ro", uri=True)
    old = sqlite3.connect(f"file:{OLD_DB.as_posix()}?mode=ro", uri=True)

    rows = []
    import zipfile
    with zipfile.ZipFile(B.SOURCE_ZIP) as archive:
        files = [n for n in archive.namelist() if n.startswith("01_学生个人MD/") and n.endswith(".md")]
        for filename in files:
            ident = Path(filename).name.split("_", 1)[0]
            name, school = roster[ident]
            source_md = archive.read(filename).decode("utf-8-sig")
            override = B.COURSE_OVERRIDES.get(ident)
            original = B.synth_override_md(source_md, override) if override else source_md
            items = B.parse_old_md(original)
            valid = {i["key"] for i in items}
            remark = reports.get((school, name), "")
            by_report, issues = B.explicit_selection(remark, items, B.course_labels(original, items))

            old_set = B.cloud_completed(old, name, school, items)
            new_set = B.cloud_completed(new, name, school, items)
            new_by_course = cloud_by_course(new, name, school, valid)
            old_by_course = cloud_by_course(old, name, school, valid)

            report_by_course: dict[str, set[str]] = {}
            for key in by_report:
                report_by_course.setdefault(key.split(":")[0], set()).add(key)

            rows.append({
                "student_id": ident, "name": name, "school": school,
                "target": len(items),
                "report_remark": remark,
                "report_count": len(by_report),
                "report_far": {bv: far(s) for bv, s in report_by_course.items()},
                "cloud_old_count": len(old_set),
                "cloud_new_count": len(new_set),
                "cloud_new_far": {bv: far(s) for bv, s in new_by_course.items()},
                "cloud_gained": len(new_set - old_set),
                "cloud_new_only": len(new_set - by_report),
                "baseline_new": len(by_report | new_set),
                "baseline_old": len(by_report | old_set),
                "issues": issues,
            })

    OUT_JSON.write_text(json.dumps(rows, ensure_ascii=False, indent=1), encoding="utf-8")

    grew = [r for r in rows if r["cloud_gained"] > 0]
    base_up = [r for r in rows if r["baseline_new"] > r["baseline_old"]]
    no_profile = [r for r in rows if r["cloud_new_count"] == 0]
    print(f"total={len(rows)}")
    print(f"后端有新增分集的同学 = {len(grew)}")
    print(f"基线因后端更新而上升的同学 = {len(base_up)}")
    print(f"后端无任何已完成记录 = {len(no_profile)}")
    tot_new = sum(r["baseline_new"] for r in rows)
    tot_old = sum(r["baseline_old"] for r in rows)
    print(f"基线合计: 旧 {tot_old} -> 新 {tot_new} (Δ+{tot_new - tot_old})")
    print(f"目标合计: {sum(r['target'] for r in rows)}")
    print("--- 后端新增 Top ---")
    for r in sorted(grew, key=lambda x: -x["cloud_gained"])[:40]:
        print(f"  {r['student_id']} {r['name']:6s} 汇报{r['report_count']:4d} 后端旧{r['cloud_old_count']:4d}->新{r['cloud_new_count']:4d} (+{r['cloud_gained']}) 基线{r['baseline_old']}->{r['baseline_new']} 目标{r['target']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
