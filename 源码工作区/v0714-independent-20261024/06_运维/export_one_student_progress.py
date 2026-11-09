"""Read-only, single-identity cloud progress export for a student recovery ZIP.

Run on the server: python3 export_one_student_progress.py SCHOOL NAME OUTPUT_ZIP
The input database is opened in read-only mode. No source tables are changed.
"""

from __future__ import annotations

import csv
import io
import json
import sqlite3
import sys
import zipfile
from pathlib import Path


def main() -> None:
    if len(sys.argv) != 4:
        raise SystemExit("usage: export_one_student_progress.py SCHOOL NAME OUTPUT_ZIP")
    school, name, output = sys.argv[1:]
    database = "/srv/studycheck/runtime/data/review_results.sqlite3"
    connection = sqlite3.connect(f"file:{database}?mode=ro", uri=True)
    connection.row_factory = sqlite3.Row
    try:
        profiles = connection.execute(
            "SELECT snapshot_json, updated_at FROM student_cloud_profiles "
            "WHERE school_name=? AND student_name=?", (school, name)
        ).fetchall()
        if len(profiles) != 1:
            raise SystemExit(f"expected exactly one profile, found {len(profiles)}")
        snapshot = json.loads(profiles[0]["snapshot_json"] or "{}")
        progress = snapshot.get("progress")
        if not isinstance(progress, dict) or not isinstance(progress.get("courses"), dict):
            raise SystemExit("cloud progress is missing or malformed")
        reviews = [dict(row) for row in connection.execute(
            "SELECT id, assignment_name, assignment_key, learning_day_key, score, max_score, "
            "status, checked_at, created_at FROM review_results "
            "WHERE school_name=? AND student_name=? ORDER BY id", (school, name)
        )]
        submissions = [dict(row) for row in connection.execute(
            "SELECT id, submission_id, assignment_key, learning_day_key, status, received_at "
            "FROM submissions WHERE school_name=? AND student_name=? ORDER BY id", (school, name)
        )]
        course_rows = []
        for key, course in progress["courses"].items():
            items = course.get("items") or []
            if isinstance(items, dict):
                items = list(items.values())
            if not isinstance(items, list):
                items = []
            course_rows.append({
                "course_key": key,
                "title": str(course.get("title") or ""),
                "video_count": len(items),
                "completed_count": sum(bool(item.get("completed")) for item in items if isinstance(item, dict)),
                "updated_at": str(course.get("updated_at") or ""),
            })
        summary = {
            "school_name": school,
            "student_name": name,
            "cloud_profile_updated_at": profiles[0]["updated_at"],
            "course_count": len(course_rows),
            "courses": course_rows,
            "review_count": len(reviews),
            "submission_count": len(submissions),
        }
        csv_output = io.StringIO()
        writer = csv.DictWriter(csv_output, fieldnames=list(course_rows[0]) if course_rows else ["course_key"])
        writer.writeheader()
        writer.writerows(course_rows)
        readme = (
            f"StudyCheck 云端学习进度恢复包\n学校：{school}\n姓名：{name}\n\n"
            "推荐恢复方法：在学生端填写同一学校全称和姓名、恢复码 12345678，点击“保存并同步云端档案”。"
            "登录后再点击首页“同步云端”。请先关闭其他设备上的软件，避免空进度回传。\n\n"
            "若云端按钮故障：关闭软件；找到该安装目录的 user_data/data/learning_progress.json；"
            "先将现有文件复制备份，再把本包中的 learning_progress.json 放入该位置；重启软件并导入原课程 MD。"
            "不要把 JSON 当作 MD 导入，不要复制到 system 目录，也不要覆盖其他同学的数据。\n\n"
            "本包来自服务器云端快照，仅含进度和作答窗口证据；云端评审/提交记录另附用于核对。"
            "原电脑独有的作业附件、下载视频、homework.db 和未同步草稿不在云端快照内，无法凭本包重建。"
            "同名 V11 课程保留原始不同键，不要人工合并。\n"
        )
        output_path = Path(output)
        if output_path.exists():
            raise SystemExit("output already exists")
        with zipfile.ZipFile(output_path, "x", compression=zipfile.ZIP_DEFLATED) as archive:
            archive.writestr("learning_progress.json", json.dumps(progress, ensure_ascii=False, indent=2))
            archive.writestr("cloud_snapshot.json", json.dumps(snapshot, ensure_ascii=False, indent=2))
            archive.writestr("learning_summary.json", json.dumps(summary, ensure_ascii=False, indent=2))
            archive.writestr("learning_summary.csv", "\ufeff" + csv_output.getvalue())
            archive.writestr("cloud_review_history.json", json.dumps(reviews, ensure_ascii=False, indent=2))
            archive.writestr("cloud_submission_history.json", json.dumps(submissions, ensure_ascii=False, indent=2))
            archive.writestr("README_恢复说明.txt", readme)
        print(json.dumps({"output": str(output_path), "summary": summary}, ensure_ascii=False))
    finally:
        connection.close()


if __name__ == "__main__":
    main()
