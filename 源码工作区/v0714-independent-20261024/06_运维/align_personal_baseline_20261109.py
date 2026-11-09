"""把某个学生的「当前进度」对齐到后端基线（manifest + 作业基线）。

背景（2026-11-09）：吴金镇在 11-06 的《进度统计》里记的是 127 集 / 10 集进度，
实际课程是黑马 C 语言 BV1Xa4y1k7LU 共 165 集，11-09 自报已完成 47 集。
后端两处数据都要跟着改，否则教师后台显示的还是旧数字：

1. ``personal_episode_lineage.json``（逐集谱系 manifest）：决定学生有没有逐集任务、
   已认定几集、剩余几集。原清单里他只在 ``unmatched_report_people`` 里出现。
2. ``personal_homework_baseline.json``（作业基线）：决定教师后台的
   「baseline_assignment_progress」起点。原值是 10。

脚本只做合并与校验，不改 ``increment_cutoff_at``——那是全局增量分界点，
一动就会把所有人的历史提交重新算一遍。

用法：
    python 06_运维/align_personal_baseline_20261109.py \
        --manifest /path/personal_episode_lineage.json \
        --baseline /path/personal_homework_baseline.json \
        --student  /path/manifest_entry.json \
        --row      /path/baseline_row.json \
        [--apply]

默认是 dry-run，只打印将要发生的改动；加 ``--apply`` 才写盘（写前自动 .bak）。
"""

from __future__ import annotations

import argparse
import json
import shutil
import sys
from datetime import datetime
from pathlib import Path
from typing import Any


def load_json(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8-sig"))


def validate_student(student: dict[str, Any]) -> list[str]:
    problems: list[str] = []
    episodes = student.get("episodes") or []
    target = int(student.get("target_count") or 0)
    if target <= 0:
        problems.append("target_count 必须大于 0")
    if len(episodes) != target:
        problems.append(f"episodes 数 {len(episodes)} ≠ target_count {target}")
    keys = [str(item.get("key") or "") for item in episodes]
    if len(set(keys)) != len(keys):
        problems.append("episodes.key 有重复")
    baseline = sum(1 for item in episodes if str(item.get("baseline_source") or "").strip())
    if baseline != int(student.get("baseline_count") or 0):
        problems.append(f"baseline_source 标记 {baseline} ≠ baseline_count {student.get('baseline_count')}")
    remaining = sum(1 for item in episodes if item.get("remaining"))
    if remaining != int(student.get("remaining_count") or 0):
        problems.append(f"remaining=True 的集数 {remaining} ≠ remaining_count {student.get('remaining_count')}")
    if baseline + remaining != target:
        problems.append(f"已认定 {baseline} + 剩余 {remaining} ≠ 总数 {target}")
    urls = [str(item.get("url") or "") for item in episodes]
    if len({url for url in urls if url}) != len(urls):
        problems.append("episodes.url 有重复")
    return problems


def validate_row(row: dict[str, Any], student: dict[str, Any]) -> list[str]:
    problems: list[str] = []
    for key in ("school_name", "student_name"):
        if not str(row.get(key) or "").strip():
            problems.append(f"{key} 不能为空")
    if int(row.get("video_total") or 0) != int(student.get("target_count") or 0):
        problems.append("基线 video_total 与学生目标集数不一致")
    for key in ("video_progress", "assignment_progress"):
        value = row.get(key)
        if not isinstance(value, int) or value < 0:
            problems.append(f"{key} 必须是非负整数")
        elif value > int(row.get("video_total") or 0):
            problems.append(f"{key} 不能大于 video_total")
    return problems


def identity(row: dict[str, Any]) -> tuple[str, str]:
    return (str(row.get("school_name") or row.get("school") or "").strip(),
            str(row.get("student_name") or row.get("name") or "").strip())


def backup(path: Path) -> Path:
    stamp = datetime.now().strftime("%Y%m%d%H%M%S")
    target = path.with_name(f"{path.name}.bak-{stamp}")
    shutil.copy2(path, target)
    return target


def write_json(path: Path, payload: dict[str, Any]) -> None:
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    tmp.replace(path)


def merge_manifest(manifest: dict[str, Any], student: dict[str, Any]) -> dict[str, Any]:
    if manifest.get("schema") != 1 or not isinstance(manifest.get("students"), list):
        raise SystemExit("manifest schema 不是 1，拒绝改写")
    target_identity = (student["school"], student["name"])
    before = None
    remaining_students: list[dict[str, Any]] = []
    for row in manifest["students"]:
        if identity(row) == target_identity:
            before = row
            continue
        remaining_students.append(row)
    remaining_students.append(student)
    remaining_students.sort(key=lambda item: (str(item.get("school") or ""), str(item.get("name") or "")))
    unchanged = bool(before) and {
        key: value for key, value in before.items() if key != "issues"
    } == {key: value for key, value in student.items() if key != "issues"}
    if not unchanged:
        manifest["students"] = remaining_students
    unmatched = manifest.get("unmatched_report_people")
    if isinstance(unmatched, list):
        manifest["unmatched_report_people"] = [
            row for row in unmatched if identity(row) != target_identity
        ]
    return {
        "existed": before is not None,
        "unchanged": unchanged,
        "students_before": len(manifest["students"]) if before is None else len(remaining_students) - (0 if unchanged else 0),
        "previous": before,
    }


def merge_baseline(baseline: dict[str, Any], row: dict[str, Any]) -> dict[str, Any]:
    if baseline.get("schema") != 1 or not isinstance(baseline.get("students"), list):
        raise SystemExit("baseline schema 不是 1，拒绝改写")
    target_identity = identity(row)
    before = None
    kept: list[dict[str, Any]] = []
    for item in baseline["students"]:
        if identity(item) == target_identity:
            before = item
            continue
        kept.append(item)
    merged = dict(before or {})
    merged.update(row)
    kept.append(merged)
    kept.sort(key=lambda item: (str(item.get("school_name") or ""), str(item.get("student_name") or "")))
    unchanged = bool(before) and all(before.get(key) == merged.get(key) for key in row)
    if not unchanged:
        baseline["students"] = kept
    return {"existed": before is not None, "unchanged": unchanged, "previous": before}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="对齐某学生的后端基线（manifest + 作业基线）")
    parser.add_argument("--manifest", type=Path, required=True)
    parser.add_argument("--baseline", type=Path, required=True)
    parser.add_argument("--student", type=Path, required=True, help="manifest 学生条目 JSON")
    parser.add_argument("--row", type=Path, required=True, help="作业基线行 JSON")
    parser.add_argument("--apply", action="store_true", help="真正写盘（默认 dry-run）")
    args = parser.parse_args(argv)

    student = load_json(args.student)
    row = load_json(args.row)
    problems = validate_student(student) + validate_row(row, student)
    if problems:
        print(json.dumps({"ok": False, "stage": "validate", "problems": problems}, ensure_ascii=False, indent=1))
        return 2

    if not args.manifest.is_file() or not args.baseline.is_file():
        print(json.dumps({"ok": False, "stage": "locate",
                          "problems": [f"找不到文件：{args.manifest}", f"找不到文件：{args.baseline}"]},
                         ensure_ascii=False, indent=1))
        return 2

    manifest = load_json(args.manifest)
    baseline = load_json(args.baseline)
    cutoff_before = baseline.get("increment_cutoff_at")

    manifest_report = merge_manifest(manifest, student)
    baseline_report = merge_baseline(baseline, row)

    summary = {
        "ok": True,
        "apply": bool(args.apply),
        "student": {"school": student["school"], "name": student["name"], "student_id": student["student_id"]},
        "manifest": {
            "path": str(args.manifest),
            "existed": manifest_report["existed"],
            "unchanged": manifest_report["unchanged"],
            "previous_baseline_count": (manifest_report["previous"] or {}).get("baseline_count"),
            "previous_target_count": (manifest_report["previous"] or {}).get("target_count"),
            "new_baseline_count": student["baseline_count"],
            "new_remaining_count": student["remaining_count"],
            "new_target_count": student["target_count"],
            "students_after": len(manifest.get("students") or []),
        },
        "baseline": {
            "path": str(args.baseline),
            "existed": baseline_report["existed"],
            "unchanged": baseline_report["unchanged"],
            "previous": baseline_report["previous"],
            "new": row,
            "cutoff_preserved": baseline.get("increment_cutoff_at") == cutoff_before,
            "students_after": len(baseline.get("students") or []),
        },
    }

    if args.apply:
        manifest_backup = backup(args.manifest)
        baseline_backup = backup(args.baseline)
        write_json(args.manifest, manifest)
        write_json(args.baseline, baseline)
        summary["backups"] = [str(manifest_backup), str(baseline_backup)]

    print(json.dumps(summary, ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
