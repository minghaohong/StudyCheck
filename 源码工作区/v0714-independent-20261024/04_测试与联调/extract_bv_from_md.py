# -*- coding: utf-8 -*-
"""只读扫描续学MD，抽取所有 (BV, p) 组合与每门课的最大P号。"""
import os
import re
import json
import collections

BASE = os.path.dirname(os.path.abspath(__file__))
MD_DIR = os.path.join(BASE, "续学MD_候选_20261101", "已核对候选MD")

LINE_RE = re.compile(
    r"-\s*P(\d+)\s*(.*?)\uff5c(.*?)\uff5chttps://www\.bilibili\.com/video/(BV[0-9A-Za-z]+)/\?p=(\d+)"
)

bv_pages = collections.defaultdict(set)     # BV -> set(p)
bv_titles = collections.defaultdict(set)    # BV -> 该BV在MD中关联的"课程名与作者"标题(仅记录行内标题不可用，留空)
bv_count = collections.Counter()            # BV -> 出现次数
files = sorted(f for f in os.listdir(MD_DIR) if f.endswith(".md"))

for fn in files:
    with open(os.path.join(MD_DIR, fn), "r", encoding="utf-8") as f:
        for line in f:
            m = LINE_RE.search(line)
            if m:
                pnum_head = int(m.group(1))
                bv = m.group(4)
                purl = int(m.group(5))
                bv_pages[bv].add(purl)
                bv_count[bv] += 1
                if pnum_head != purl:
                    bv_titles[bv].add(("MISMATCH_HEAD", fn, pnum_head, purl))

result = {}
for bv in sorted(bv_pages):
    result[bv] = {
        "max_p": max(bv_pages[bv]),
        "min_p": min(bv_pages[bv]),
        "distinct_p": len(bv_pages[bv]),
        "occurrences": bv_count[bv],
        "pages": sorted(bv_pages[bv]),
        "anomalies": sorted(bv_titles.get(bv, [])),
    }

out = os.path.join(BASE, "_bv_extract.json")
with open(out, "w", encoding="utf-8") as f:
    json.dump(result, f, ensure_ascii=False, indent=2)

print("MD文件数:", len(files))
print("不同BV数:", len(result))
print("不同(BV,p)组合总数:", sum(v["distinct_p"] for v in result.values()))
print("分集行总数:", sum(v["occurrences"] for v in result.values()))
print()
for bv, v in result.items():
    print(f"{bv}  p范围 {v['min_p']}-{v['max_p']}  不同P {v['distinct_p']}  行数 {v['occurrences']}  异常 {len(v['anomalies'])}")
