#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""检查 review_results 库的表结构，并定位 E2E 测试残留（cleanup 是否漏了表）。"""
import sqlite3

DB = "/srv/studycheck/runtime/data/review_results.sqlite3"
conn = sqlite3.connect(DB)
conn.row_factory = sqlite3.Row

tables = [r[0] for r in conn.execute(
    "SELECT name FROM sqlite_master WHERE type='table' ORDER BY name")]
print("tables:", tables)
print()

for t in tables:
    cols = [r[1] for r in conn.execute(f"PRAGMA table_info({t})")]
    total = conn.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0]
    print(f"== {t}  (总行数 {total})")
    print("   cols:", cols)
    # 找出所有含 E2E 标记的行
    for col in cols:
        if col in ("student_id", "assignment_key", "assignment_name", "upload_id",
                   "batch_id", "class_name", "school_name", "submission_id"):
            try:
                n = conn.execute(
                    f"SELECT COUNT(*) FROM {t} WHERE {col} LIKE 'E2E%'").fetchone()[0]
                if n:
                    rows = conn.execute(
                        f"SELECT * FROM {t} WHERE {col} LIKE 'E2E%' LIMIT 3").fetchall()
                    print(f"   >>> {col} 含 E2E 残留 {n} 行，示例:")
                    for r in rows:
                        print("      ", {k: (str(v)[:60] if v is not None else None)
                                          for k, v in dict(r).items()})
            except sqlite3.OperationalError as exc:
                print(f"   ({col} 查询失败: {exc})")
    print()
