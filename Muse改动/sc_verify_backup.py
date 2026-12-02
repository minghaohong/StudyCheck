#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
StudyCheck 备份试跑验证脚本（M8 第 1 段试跑专用，不装机、不常驻）
用法：python3 sc_verify_backup.py <源库目录> <备份副本目录>
对三个库逐一核对：
  1. 文件头是 SQLite 格式；
  2. 副本 PRAGMA integrity_check == ok；
  3. 表清单（sqlite_master）与现库一致；
  4. 逐表行数与现库比对（逐行打印；现库是活的，若行数有差会标 WARN 并给出差值，
     试跑时备份与验证背靠背跑，窗口只有数秒，正常应为 0 差）；
  5. page_count 比对。
只读：源库用 mode=ro 打开，不动生产数据库。退出码 0 全过，1 有 FAIL。
"""

import os
import sqlite3
import sys

DBS = ["accounts.sqlite3", "review_results.sqlite3", "learning_sessions.db"]
SQLITE_HEADER = b"SQLite format 3\x00"


def table_counts(conn):
    tables = [r[0] for r in conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name")]
    out = {}
    for t in tables:
        out[t] = conn.execute('SELECT COUNT(*) FROM "%s"' % t.replace('"', '""')).fetchone()[0]
    return out


def check_one(src, dst):
    name = os.path.basename(src)
    fails = []
    with open(dst, "rb") as f:
        ok = f.read(16) == SQLITE_HEADER
    print("[%s] 文件头 SQLite：%s" % (name, "OK" if ok else "FAIL"))
    if not ok:
        return 1
    d = sqlite3.connect("file:%s?mode=ro" % dst, uri=True, timeout=30)
    try:
        row = d.execute("PRAGMA integrity_check").fetchone()
        print("[%s] 副本 integrity_check：%s" % (name, row[0] if row else "FAIL"))
        if not row or row[0] != "ok":
            return 1
        dst_counts = table_counts(d)
        dst_pages = d.execute("PRAGMA page_count").fetchone()[0]
    finally:
        d.close()
    s = sqlite3.connect("file:%s?mode=ro" % src, uri=True, timeout=30)
    try:
        src_counts = table_counts(s)
        src_pages = s.execute("PRAGMA page_count").fetchone()[0]
    finally:
        s.close()
    if set(src_counts) != set(dst_counts):
        print("[%s] 表清单不一致：现库 %d 张、副本 %d 张 FAIL"
              % (name, len(src_counts), len(dst_counts)))
        print("  只在现库：%s；只在副本：%s"
              % (sorted(set(src_counts) - set(dst_counts)), sorted(set(dst_counts) - set(src_counts))))
        return 1
    print("[%s] 表清单一致：%d 张表" % (name, len(src_counts)))
    diff = 0
    for t in sorted(src_counts):
        if src_counts[t] != dst_counts[t]:
            print("[%s]   行数差 %s：现库 %d，副本 %d（差 %+d）WARN"
                  % (name, t, src_counts[t], dst_counts[t], dst_counts[t] - src_counts[t]))
            diff += 1
    if diff == 0:
        print("[%s] 逐表行数全部一致" % name)
    print("[%s] page_count：现库 %d，副本 %d（%s）"
          % (name, src_pages, dst_pages, "一致" if src_pages == dst_pages else "不一致 WARN"))
    print("[%s] 大小：现库 %d 字节，副本 %d 字节"
          % (name, os.path.getsize(src), os.path.getsize(dst)))
    return 1 if (diff or src_pages != dst_pages) else 0


def main():
    src_dir, bak_dir = sys.argv[1], sys.argv[2]
    print("源库目录：%s" % src_dir)
    print("备份目录：%s" % bak_dir)
    rc = 0
    for name in DBS:
        rc |= check_one(os.path.join(src_dir, name), os.path.join(bak_dir, name))
        print("---")
    print("验证结果：%s" % ("全部通过" if rc == 0 else "有差异，见上（WARN=现库在跑、行数自然增长所致，需人工看差值）"))
    return rc


if __name__ == "__main__":
    sys.exit(main())
