# -*- coding: utf-8 -*-
"""只读：核对每份MD头部『本版剩余 N 集』与该MD实际分集行数是否一致。"""
import os
import re
import json

BASE = os.path.dirname(os.path.abspath(__file__))
MD_DIR = os.path.join(BASE, "续学MD_候选_20261101", "已核对候选MD")
LINE_RE = re.compile(
    r"^-\s*P(\d+)\s+(.*?)\uff5c\d+:\d\d\uff5chttps://www\.bilibili\.com/video/(BV[0-9A-Za-z]+)/\?p=(\d+)"
)
REMAIN_RE = re.compile(r"本版剩余\s*(\d+)\s*集")
BASELINE_RE = re.compile(r"已有\s*(\d+)\s*集")

rows = []
for fn in sorted(os.listdir(MD_DIR)):
    if not fn.endswith(".md"):
        continue
    with open(os.path.join(MD_DIR, fn), "r", encoding="utf-8") as f:
        text = f.read()
    m = REMAIN_RE.search(text)
    mb = BASELINE_RE.search(text)
    declared = int(m.group(1)) if m else None
    baseline = int(mb.group(1)) if mb else None
    n = sum(1 for l in text.splitlines() if LINE_RE.match(l.strip()))
    rows.append({"file": fn, "declared_remaining": declared,
                 "baseline_done": baseline, "actual_rows": n,
                 "ok": (declared == n)})
    if declared != n:
        print(f"!! 不一致 {fn[:38]:<38s} 声明剩余{declared:>4d}  实际行{n:>4d}")

bad = [r for r in rows if not r["ok"]]
print()
print(f"MD 文件总数: {len(rows)}")
print(f"『本版剩余』与实际行数不一致的文件数: {len(bad)}")
with open(os.path.join(BASE, "_remaining_check.json"), "w", encoding="utf-8") as f:
    json.dump(rows, f, ensure_ascii=False, indent=2)
