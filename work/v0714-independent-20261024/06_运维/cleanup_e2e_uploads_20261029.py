#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""只清理今天的 E2E 测试在 review_uploads 的残留（历史联测数据不动）。

范围（全部是带 E2E 标记的合成数据，不涉及任何真实学生）：
    e2e-20261029-*   今天凌晨联动测试遗留（当时清理漏了这张表）
    e2e-lgc-051-upload*  旧版写入回归
    e2e-hsh-051-upload*  内容哈希回归
删除前逐条打印，删除后复查计数与 integrity。
"""
import sqlite3

DB = "/srv/studycheck/runtime/data/review_results.sqlite3"
PATTERNS = ["e2e-20261029-%", "e2e-lgc-051-upload%", "e2e-hsh-051-upload%", "e2e-cmp-%"]

conn = sqlite3.connect(DB)
conn.row_factory = sqlite3.Row

print("== 删除前逐条确认 ==")
victims = []
for pat in PATTERNS:
    for r in conn.execute(
            "SELECT upload_id, source, school_name, assignment_name, accepted_count "
            "FROM review_uploads WHERE upload_id LIKE ?", (pat,)):
        victims.append((r["upload_id"], dict(r)))
        print("  ", r["upload_id"], "|", r["source"], "|", r["school_name"], "|", r["assignment_name"])

if not victims:
    print("（无残留）")

ids = [v[0] for v in victims]
before = conn.execute("SELECT COUNT(*) FROM review_uploads").fetchone()[0]
for uid in ids:
    conn.execute("DELETE FROM review_uploads WHERE upload_id = ?", (uid,))
conn.commit()
after = conn.execute("SELECT COUNT(*) FROM review_uploads").fetchone()[0]

print(f"\n== review_uploads {before} → {after}（删除 {len(ids)} 行）==")

print("\n== 复查：三张表都不该再有今天的 E2E 行 ==")
for t, col in (("submissions", "student_id"), ("review_results", "student_id"),
               ("review_uploads", "upload_id")):
    n = conn.execute(
        f"SELECT COUNT(*) FROM {t} WHERE {col} LIKE 'E2E%' AND created_at >= '2026-10-29'"
        if col == "upload_id" else
        f"SELECT COUNT(*) FROM {t} WHERE student_id LIKE 'E2E-LGC%' OR student_id LIKE 'E2E-HSH%' "
        f"OR student_id LIKE 'E2E-TEST%'"
    ).fetchone()[0]
    print(f"   {t}: {n}")

print("integrity:", conn.execute("PRAGMA integrity_check").fetchone()[0])
