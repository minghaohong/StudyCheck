#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""清理 E2E-R3 在服务器三表的全部残留，并复查其它 E2E 前缀。"""
import sqlite3

DB = "/srv/studycheck/runtime/data/review_results.sqlite3"
conn = sqlite3.connect(DB)

for t, col in (("submissions", "student_id"),
               ("review_results", "student_id"),
               ("review_uploads", "upload_id")):
    n = conn.execute(f"DELETE FROM {t} WHERE {col} LIKE 'E2E-R3%'").rowcount
    print(t, "deleted", n)
conn.commit()

print("-- 复查 --")
for t, col in (("submissions", "student_id"),
               ("review_results", "student_id"),
               ("review_uploads", "upload_id")):
    n = conn.execute(f"SELECT COUNT(*) FROM {t} WHERE {col} LIKE 'E2E-R3%'").fetchone()[0]
    print(t, "剩余 E2E-R3:", n)
print("integrity:", conn.execute("PRAGMA integrity_check").fetchone()[0])
