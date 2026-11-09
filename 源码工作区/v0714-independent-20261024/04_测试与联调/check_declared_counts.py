# -*- coding: utf-8 -*-
"""只读：核对 MD 入口行声明的『实际计入 N 集 / 合集目录共 M 集』与实际行数、API 分集数。"""
import os
import re
import json
import collections

BASE = os.path.dirname(os.path.abspath(__file__))
MD_DIR = os.path.join(BASE, "续学MD_候选_20261101", "已核对候选MD")
LINE_RE = re.compile(
    r"^-\s*P(\d+)\s+(.*?)\uff5c\d+:\d\d\uff5chttps://www\.bilibili\.com/video/(BV[0-9A-Za-z]+)/\?p=(\d+)"
)
ENTRY_RE = re.compile(
    r"^-\s*(.+?)\uff08(BV[0-9A-Za-z]+)\uff09\uff1a选定\s*P(\d+)\u2013P(\d+)\uff0c实际计入\s*(\d+)\s*集\uff1b合集目录共\s*(\d+)\s*集"
)

with open(os.path.join(BASE, "_bili_verify_result.json"), "r", encoding="utf-8") as f:
    verify = json.load(f)

per_file_rows = collections.defaultdict(collections.Counter)  # file -> BV -> rows
entries = []          # (file, bv, title, p_start, p_end, declared_count, declared_total)
unparsed_entries = []

for fn in sorted(os.listdir(MD_DIR)):
    if not fn.endswith(".md"):
        continue
    with open(os.path.join(MD_DIR, fn), "r", encoding="utf-8") as f:
        lines = f.read().splitlines()
    for line in lines:
        s = line.strip()
        m = ENTRY_RE.match(s)
        if m:
            entries.append((fn, m.group(2), m.group(1), int(m.group(3)),
                            int(m.group(4)), int(m.group(5)), int(m.group(6))))
            continue
        m2 = LINE_RE.match(s)
        if m2:
            per_file_rows[fn][m2.group(3)] += 1

# 入口行未能解析的情况
ENTRY_LOOSE = re.compile(r"^-\s*(.+?)\uff08(BV[0-9A-Za-z]+)\uff09\uff1a")
parsed_keys = {(e[0], e[1]) for e in entries}
for fn in sorted(os.listdir(MD_DIR)):
    if not fn.endswith(".md"):
        continue
    with open(os.path.join(MD_DIR, fn), "r", encoding="utf-8") as f:
        for line in f:
            s = line.strip()
            m = ENTRY_LOOSE.match(s)
            if m and (fn, m.group(2)) not in parsed_keys:
                unparsed_entries.append((fn, m.group(2), s[:110]))

print("=" * 78)
print("A. 入口行声明『实际计入 N 集』 vs 该MD中该BV的实际分集行数")
print("=" * 78)
count_bad = []
for fn, bv, title, ps, pe, declared, dtotal in entries:
    actual = per_file_rows[fn].get(bv, 0)
    flag = "OK" if actual == declared else "!!不一致"
    if actual != declared:
        count_bad.append((fn, bv, declared, actual))
    print(f"{flag:<8s} {fn[:34]:<34s} {bv}  声明{declared:>4d}  实际行{actual:>4d}")

print()
print("不一致条目数:", len(count_bad))

print()
print("=" * 78)
print("B. 入口行声明『合集目录共 M 集』 vs B站 API 实际分集数")
print("=" * 78)
total_bad = []
for fn, bv, title, ps, pe, declared, dtotal in entries:
    api_n = verify["bv"].get(bv, {}).get("api_page_count")
    ok = (api_n == dtotal)
    if not ok:
        total_bad.append((fn, bv, dtotal, api_n))
    print(f"{'OK' if ok else '!!不一致':<8s} {bv}  MD声明{dtotal:>4d}  API实际{api_n:>4d}  {fn[:30]}")

print()
print("合集总数不一致条目数:", len(total_bad))
for x in total_bad:
    print("   ", x)

print()
print("=" * 78)
print("C. 入口行『选定 Px–Py』 vs 实际分集行 P 范围")
print("=" * 78)
range_bad = []
for fn, bv, title, ps, pe, declared, dtotal in entries:
    api_nums = set(verify["bv"].get(bv, {}).get("api_page_numbers", []))
    rows = []
    with open(os.path.join(MD_DIR, fn), "r", encoding="utf-8") as f:
        for line in f:
            m = LINE_RE.match(line.strip())
            if m and m.group(3) == bv:
                rows.append(int(m.group(4)))
    if not rows:
        continue
    lo, hi = min(rows), max(rows)
    if lo < ps or hi > pe:
        range_bad.append((fn, bv, ps, pe, lo, hi))
        print(f"!! 越界  {fn[:32]} {bv} 声明P{ps}-{pe} 实际行P{lo}-{hi}")
print("选定范围越界条目数:", len(range_bad))

print()
print("=" * 78)
print("D. 入口行格式未能解析的条目")
print("=" * 78)
for x in unparsed_entries:
    print("   ", x)
print("未解析条目数:", len(unparsed_entries))

with open(os.path.join(BASE, "_declared_check.json"), "w", encoding="utf-8") as f:
    json.dump({"entries": entries, "count_bad": count_bad,
               "total_bad": total_bad, "range_bad": range_bad,
               "unparsed": unparsed_entries}, f, ensure_ascii=False, indent=2)
