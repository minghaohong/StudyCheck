# -*- coding: utf-8 -*-
"""只读：对全部 1547 个 (BV,p) 组合做分集存在性 + 分集标题全量核对。"""
import os
import re
import json
import collections

BASE = os.path.dirname(os.path.abspath(__file__))
MD_DIR = os.path.join(BASE, "续学MD_候选_20261101", "已核对候选MD")
LINE_RE = re.compile(
    r"-\s*P(\d+)\s*(.*?)\uff5c(\d+):(\d\d)\uff5chttps://www\.bilibili\.com/video/(BV[0-9A-Za-z]+)/\?p=(\d+)"
)

with open(os.path.join(BASE, "_title_check_result.json"), "r", encoding="utf-8") as f:
    tc = json.load(f)
api_parts = {k: {int(kk): vv for kk, vv in v.items()} for k, v in tc["api_parts"].items()}
with open(os.path.join(BASE, "_bili_verify_result.json"), "r", encoding="utf-8") as f:
    verify = json.load(f)


def norm(s):
    return re.sub(r"\s+", "", s or "")


combos = {}          # (bv,p) -> {'titles':set,'dur':set,'files':set}
dur_mismatch = []
title_mismatch = []
not_exist = []
line_total = 0

for fn in sorted(os.listdir(MD_DIR)):
    if not fn.endswith(".md"):
        continue
    with open(os.path.join(MD_DIR, fn), "r", encoding="utf-8") as f:
        for line in f:
            m = LINE_RE.search(line)
            if not m:
                continue
            line_total += 1
            bv, p = m.group(5), int(m.group(6))
            title = m.group(2).strip()
            dur = int(m.group(3)) * 60 + int(m.group(4))
            key = (bv, p)
            e = combos.setdefault(key, {"titles": set(), "dur": set(), "files": set()})
            e["titles"].add(title)
            e["dur"].add(dur)
            e["files"].add(fn)

print(f"MD 分集行总数: {line_total}")
print(f"不同 (BV,p) 组合: {len(combos)}")

for (bv, p), e in sorted(combos.items()):
    parts = api_parts.get(bv, {})
    if p not in parts:
        not_exist.append((bv, p, sorted(e["files"])[:3]))
        continue
    api_t = parts[p]
    md_t = sorted(e["titles"])[0]
    if norm(api_t) != norm(md_t):
        title_mismatch.append((bv, p, md_t, api_t))
    # 时长核对（API 需另取，此处仅记录MD内部多份是否一致）
    if len(e["dur"]) > 1:
        dur_mismatch.append((bv, p, sorted(e["dur"])))

print()
print("不存在的 (BV,p):", len(not_exist))
for x in not_exist[:20]:
    print("   ", x)
print("分集标题不一致:", len(title_mismatch))
for x in title_mismatch[:20]:
    print(f"    {x[0]} p{x[1]}  MD『{x[2][:40]}』 API『{x[3][:40]}』")
print("同一组合在不同MD中时长不一致:", len(dur_mismatch))
for x in dur_mismatch[:10]:
    print("   ", x)

# 每门课 P 号连续性
print()
print("=" * 78)
print("MD 内 P 号覆盖情况（相对实际分集数）")
print("=" * 78)
for bv in sorted(combos and verify["bv"]):
    ps = sorted(p for (b, p) in combos if b == bv)
    n = verify["bv"][bv].get("api_page_count")
    miss_in_range = sorted(set(range(min(ps), max(ps) + 1)) - set(ps))
    if n is None:
        verdict = "⚠BV无效"
    else:
        verdict = "越界!" if max(ps) > n else "OK"
    print(f"{bv}  MD用P {min(ps)}-{max(ps)} 共{len(ps)}个  实际{n if n else '—'}集  {verdict}"
          f"{'  区间内缺P:' + str(miss_in_range[:10]) if miss_in_range else ''}")

with open(os.path.join(BASE, "_full_verify_result.json"), "w", encoding="utf-8") as f:
    json.dump({
        "line_total": line_total,
        "combo_total": len(combos),
        "not_exist": not_exist,
        "title_mismatch": title_mismatch,
        "dur_inconsistent": dur_mismatch,
    }, f, ensure_ascii=False, indent=2)
