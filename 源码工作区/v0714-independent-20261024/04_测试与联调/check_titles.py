# -*- coding: utf-8 -*-
"""只读：核对 MD 中课程标题/分集标题 与 B站 API 返回标题是否一致。"""
import os
import re
import json
import collections

BASE = os.path.dirname(os.path.abspath(__file__))
MD_DIR = os.path.join(BASE, "续学MD_候选_20261101", "已核对候选MD")

LINE_RE = re.compile(
    r"-\s*P(\d+)\s*(.*?)\uff5c(.*?)\uff5chttps://www\.bilibili\.com/video/(BV[0-9A-Za-z]+)/\?p=(\d+)"
)
COURSE_ROW_RE = re.compile(r"\|\s*课程名与作者\s*\|\s*(.*?)\s*\|")
ENTRY_RE = re.compile(r"-\s*(.*?)\uff08(BV[0-9A-Za-z]+)\uff09\uff1a")

# 1) 抽取每个 (BV,p) 在 MD 中的分集标题（同一组合可能有多份MD，取全部）
md_ep_title = collections.defaultdict(lambda: collections.defaultdict(set))
# 2) 抽取每份 MD 声明的课程标题
md_course_title = collections.defaultdict(set)
# 3) 入口行中的课程标题
md_entry_title = collections.defaultdict(set)

for fn in sorted(os.listdir(MD_DIR)):
    if not fn.endswith(".md"):
        continue
    with open(os.path.join(MD_DIR, fn), "r", encoding="utf-8") as f:
        text = f.read()
    m = COURSE_ROW_RE.search(text)
    if m:
        pass
    for line in text.splitlines():
        m2 = LINE_RE.search(line)
        if m2:
            title = m2.group(2).strip()
            bv = m2.group(4)
            p = int(m2.group(5))
            md_ep_title[bv][p].add(title)
        m3 = ENTRY_RE.search(line)
        if m3:
            md_entry_title[m3.group(2)].add(m3.group(1).strip())
    for line in text.splitlines():
        if "课程名与作者" in line and line.strip().startswith("|"):
            cells = [c.strip() for c in line.strip().strip("|").split("|")]
            if len(cells) >= 2 and cells[1]:
                # 需要配合同一表格中的BV：从该文本里找入口行
                for mm in ENTRY_RE.finditer(text):
                    pass
    # 课程标题与该MD涉及的主BV关联：取该MD中出现次数最多的BV
    bv_count = collections.Counter()
    for line in text.splitlines():
        m2 = LINE_RE.search(line)
        if m2:
            bv_count[m2.group(4)] += 1
    m4 = COURSE_ROW_RE.search(text)
    if m4 and bv_count:
        main_bv = bv_count.most_common(1)[0][0]
        md_course_title[main_bv].add(m4.group(1).strip())

with open(os.path.join(BASE, "_bili_verify_result.json"), "r", encoding="utf-8") as f:
    verify = json.load(f)

# 需要 API 的分集标题 -> 重新拉一次（复用已存的分集号不够，需标题）
import urllib.request, time
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/122.0.0.0 Safari/537.36")
H = {"User-Agent": UA, "Referer": "https://www.bilibili.com/"}

api_parts = {}
for bv in sorted(verify["bv"]):
    for attempt in range(4):
        try:
            req = urllib.request.Request(
                f"https://api.bilibili.com/x/player/pagelist?bvid={bv}&jsonp=jsonp", headers=H)
            with urllib.request.urlopen(req, timeout=25) as r:
                d = json.loads(r.read().decode("utf-8"))
            api_parts[bv] = {pg["page"]: pg.get("part", "") for pg in d.get("data", [])}
            break
        except Exception:
            time.sleep(2 * (attempt + 1))
    time.sleep(1.0)

with open(os.path.join(BASE, "_link_samples.txt"), "r", encoding="utf-8") as f:
    samples = [(l.split()[0], int(l.split()[1])) for l in f if l.strip()]


def norm(s):
    return re.sub(r"\s+", "", s or "")


print("=" * 78)
print("A. 抽样 (BV,p) 的 MD 分集标题 vs B站实际分集标题")
print("=" * 78)
title_rows = []
mismatch = 0
checked = 0
for bv, p in samples:
    api_t = api_parts.get(bv, {}).get(p, "")
    md_ts = sorted(md_ep_title.get(bv, {}).get(p, set()))
    md_t = md_ts[0] if md_ts else ""
    checked += 1
    same = norm(api_t) == norm(md_t)
    # 允许 MD 标题带前缀 "P007 " 之类已被正则剥离；再做包含性判定
    contain = (norm(api_t) and norm(md_t) and
               (norm(api_t) in norm(md_t) or norm(md_t) in norm(api_t)))
    if not md_ts:
        # (BV,p) 在 B站存在，但 MD 中已无此行（已学集被剔除 / 换课），非链接问题
        verdict = "MD中已无此行（已学剔除或换课）"
    else:
        verdict = "一致" if same else ("包含(前缀/截断差异)" if contain else "不符")
        if not same and not contain:
            mismatch += 1
    title_rows.append({
        "bvid": bv, "p": p, "md_title": md_t, "api_title": api_t,
        "verdict": verdict, "md_variants": len(md_ts),
    })
    print(f"{bv} p{p:<4d} {verdict:<18s} MD『{md_t[:34]}』 API『{api_t[:34]}』")

print()
print("=" * 78)
print("B. MD 声明的课程标题 vs B站视频标题")
print("=" * 78)
course_rows = []
for bv in sorted(verify["bv"]):
    api_title = verify["bv"][bv].get("title", "")
    declared = sorted(md_course_title.get(bv, set()))
    entry = sorted(md_entry_title.get(bv, set()))
    d = declared[0] if declared else (entry[0] if entry else "")
    ok = norm(api_title) == norm(d) or (norm(api_title) and norm(d) and norm(api_title) in norm(d))
    course_rows.append({
        "bvid": bv, "api_title": api_title, "md_declared": d,
        "verdict": "一致" if ok else "不符",
    })
    print(f"{bv} {'一致' if ok else '!!不符'}  API『{api_title[:40]}』")
    if not ok:
        print(f"        MD 『{d[:60]}』")

with open(os.path.join(BASE, "_title_check_result.json"), "w", encoding="utf-8") as f:
    json.dump({"samples": title_rows, "courses": course_rows,
               "api_parts": {k: v for k, v in api_parts.items()}},
              f, ensure_ascii=False, indent=2)

print()
print(f"抽样标题核对：检查 {checked} 条，完全不一致 {mismatch} 条")
print("结果已写入 _title_check_result.json")
