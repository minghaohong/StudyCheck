#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""R2 清理：删除 E2E联调学生 在服务器的补时申请与云档案（合成数据，无真实学生）。"""
import sqlite3

DB = "/srv/studycheck/runtime/data/review_results.sqlite3"
NAME = "E2E联调学生"
SCHOOL = "E2E联调学校"

conn = sqlite3.connect(DB)
conn.row_factory = sqlite3.Row

rows = conn.execute(
    "SELECT request_id, status, window_seconds FROM answer_window_requests "
    "WHERE student_name = ? AND school_name = ?", (NAME, SCHOOL)).fetchall()
print("answer_window_requests 命中:", len(rows))
for r in rows:
    print("  ", dict(r))

before = conn.execute("SELECT COUNT(*) FROM answer_window_requests").fetchone()[0]
conn.execute("DELETE FROM answer_window_requests WHERE student_name = ? AND school_name = ?",
             (NAME, SCHOOL))

profiles = conn.execute(
    "SELECT rowid FROM student_cloud_profiles WHERE student_name = ? AND school_name = ?",
    (NAME, SCHOOL)).fetchall()
print("student_cloud_profiles 命中:", len(profiles))
for r in profiles:
    conn.execute("DELETE FROM student_cloud_profiles WHERE rowid = ?", (r["rowid"],))
conn.commit()

after = conn.execute("SELECT COUNT(*) FROM answer_window_requests").fetchone()[0]
left = conn.execute("SELECT COUNT(*) FROM student_cloud_profiles WHERE student_name = ?",
                    (NAME,)).fetchone()[0]
print(f"answer_window_requests {before} → {after}；profiles 残留 {left}")
print("integrity:", conn.execute("PRAGMA integrity_check").fetchone()[0])
