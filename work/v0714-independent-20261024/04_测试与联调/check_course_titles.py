# -*- coding: utf-8 -*-
"""只读：按每份MD『课程入口与核对依据』段落中显式标注的 BV，核对课程标题。"""
import os
import re
import json
import collections

BASE = os.path.dirname(os.path.abspath(__file__))
MD_DIR = os.path.join(BASE, "续学MD_候选_20261101", "已核对候选MD")
ENTRY_RE = re.compile(r"^-\s*(.+?)\uff08(BV[0-9A-Za-z]+)\uff09\uff1a(.+)$")

entry_titles = collections.defaultdict(set)
entry_files = collections.defaultdict(set)
no_entry_files = []

for fn in sorted(os.listdir(MD_DIR)):
    if not fn.endswith(".md"):
        continue
    with open(os.path.join(MD_DIR, fn), "r", encoding="utf-8") as f:
        lines = f.read().splitlines()
    found = False
    for line in lines:
        m = ENTRY_RE.match(line.strip())
        if m:
            entry_titles[m.group(2)].add(m.group(1).strip())
            entry_files[m.group(2)].add(fn)
            found = True
    if not found:
        no_entry_files.append(fn)

with open(os.path.join(BASE, "_bili_verify_result.json"), "r", encoding="utf-8") as f:
    verify = json.load(f)


def norm(s):
    return re.sub(r"\s+", "", s or "")


print("=" * 78)
print("课程标题核对（基于 MD『课程入口与核对依据』显式 BV 标注）")
print("=" * 78)
rows = []
for bv in sorted(verify["bv"]):
    api_title = verify["bv"][bv].get("title", "")
    titles = sorted(entry_titles.get(bv, set()))
    t = titles[0] if titles else ""
    if not t:
        verdict = "无入口行"
    elif norm(api_title) == norm(t):
        verdict = "一致"
    elif norm(api_title) and norm(api_title) in norm(t):
        verdict = "一致(API标题被MD完整包含)"
    elif norm(api_title) and norm(t) and norm(t) in norm(api_title):
        verdict = "部分一致(MD为API标题片段)"
    else:
        verdict = "不符"
    rows.append({"bvid": bv, "api_title": api_title, "md_entry_title": t,
                 "verdict": verdict, "md_count": len(entry_files.get(bv, set())),
                 "all_md_titles": titles})
    print(f"{bv}  {verdict:<24s} MD数={len(entry_files.get(bv,set())):>2d}")
    print(f"     API: {api_title}")
    print(f"     MD : {t}")

print()
print("无入口行的MD文件数:", len(no_entry_files))
if no_entry_files:
    print("  示例:", no_entry_files[:5])

# 未在 MD 入口行出现但 MD 分集行出现的 BV（理论上不应有）
with open(os.path.join(BASE, "_bv_extract.json"), "r", encoding="utf-8") as f:
    bv_extract = json.load(f)
orphan = [bv for bv in bv_extract if bv not in entry_titles]
print("分集行出现但无入口行的BV:", orphan)

with open(os.path.join(BASE, "_course_title_check.json"), "w", encoding="utf-8") as f:
    json.dump(rows, f, ensure_ascii=False, indent=2)
print("已写入 _course_title_check.json")
