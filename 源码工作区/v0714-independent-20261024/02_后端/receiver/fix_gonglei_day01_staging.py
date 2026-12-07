"""贡磊 day01 故障 0 分修复脚本（prof-batch2 第 4 项·staging 备件）。

只备脚本、不执行：绝不在任何生产库上跑；落盘时由铭浩点头后在
生产库上人工执行，且先备份 review_results.db。

背景：贡磊 day01 的 0 分不是真实 0 分，是本机 Codex 不可用时批改器
故障落的 0（issues 含 runtime_error "Codex CLI 返回异常。"，
summary "本机 Codex 不可用，已跳过 AI 自查提交，等待老师人工复核。"，
extra.self_check passed=false、耗时 0；day02 100、day03 63 是真实分）。
新版接收端写评审行时已直接判故障写 NULL，本脚本只修历史这一行。

动作：把匹配行 score 置 NULL、status 置 needs_manual_review、
grade_pending_reason 置 grader_fault；同时把旧行归档进 review_history
（checked_at/score/内容哈希/版本号照附 A 口径）。
触发重评：改完后由教师在教师端对该行重新自查/人工复核即可，
本脚本不自动改分。

用法（先干跑核对，再确认执行）：
    python fix_gonglei_day01_staging.py /path/to/review_results.db --dry-run
    python fix_gonglei_day01_staging.py /path/to/review_results.db --confirm
"""

from __future__ import annotations

import hashlib
import sqlite3
import sys
from pathlib import Path


MATCH_SQL = """
SELECT id, school_name, assignment_name, assignment_key, learning_day_key,
       student_name, checked_at, score, max_score, status, summary
FROM review_results
WHERE student_name = '贡磊'
  AND score = 0
  AND (learning_day_key = 'day01' OR learning_day_label LIKE '%01%')
  AND (summary LIKE '%Codex 不可用%' OR issues_json LIKE '%runtime_error%')
"""


def main() -> int:
    if len(sys.argv) < 2 or "--dry-run" not in sys.argv and "--confirm" not in sys.argv:
        print(__doc__)
        return 2
    db_path = Path(sys.argv[1])
    dry_run = "--dry-run" in sys.argv
    if not db_path.exists():
        print(f"库不存在：{db_path}")
        return 2
    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row
    rows = conn.execute(MATCH_SQL).fetchall()
    if not rows:
        print("没有匹配到贡磊 day01 故障 0 分行，未做任何改动。")
        return 0
    for row in rows:
        print(
            f"匹配：id={row['id']} {row['school_name']} {row['student_name']} "
            f"{row['assignment_name']} {row['learning_day_key']} "
            f"score={row['score']} status={row['status']} checked_at={row['checked_at']}"
        )
    if dry_run:
        print(f"干跑：共 {len(rows)} 行，上面这些将被改成 score=NULL + needs_manual_review + grader_fault。未写入。")
        return 0
    for row in rows:
        content = f"{row['assignment_name']}|{row['learning_day_key']}|{row['student_name']}|{row['checked_at']}|0"
        sha = hashlib.sha256(content.encode("utf-8")).hexdigest()
        conn.execute(
            "INSERT INTO review_history (review_result_id, school_name, assignment_name,"
            " learning_day_key, student_name, student_id, checked_at, score, max_score,"
            " content_sha256, version, upload_id, archived_at)"
            " SELECT id, school_name, assignment_name, learning_day_key, student_name,"
            " student_id, checked_at, score, max_score, ?,"
            " COALESCE((SELECT MAX(version) FROM submissions"
            " WHERE school_name = review_results.school_name"
            " AND assignment_name = review_results.assignment_name"
            " AND learning_day_key = review_results.learning_day_key"
            " AND student_name = review_results.student_name), 1),"
            " upload_id, datetime('now')"
            " FROM review_results WHERE id = ?",
            (sha, row["id"]),
        )
        conn.execute(
            "UPDATE review_results SET score = NULL, status = 'needs_manual_review',"
            " grade_pending_reason = 'grader_fault', updated_at = datetime('now')"
            " WHERE id = ?",
            (row["id"],),
        )
    conn.commit()
    print(f"已修复 {len(rows)} 行：score=NULL，status=needs_manual_review，旧行已归档进 review_history。")
    print("下一步：教师在教师端对该行重新自查或人工复核出分。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
