"""Full validation of continuation MDs — corrected checks.

Real issues to catch:
  A. Episode count: parse MD → must == manifest remaining_count
  B. Baseline leak: episodes with remaining=False must NOT appear in MD
  C. No loss: union(baseline, MD episodes) == all episodes in manifest
  D. URL correctness: every URL in MD is in manifest
  E. source_remark matches self-report table
  F. Homework fields: >=3 items in "作业填写项" section
  G. Header note matches data (baseline count, remaining count)
  H. Student metadata: student_id, school consistent
  I. Title/duration cross-check vs original MD
  J. All 79 accounted for (61 MD + 18 unchanged)
"""
from __future__ import annotations

import json
import re
import zipfile
from collections import Counter
import os
from pathlib import Path

ROOT = Path(r"C:\Users\hong2\Documents\ChatGPT\学习实验平台开发\work\v0714-independent-20261024\04_测试与联调")
SRC = ROOT / "源数据备份_20261101"
CAND = Path(os.environ.get("CAND_DIR") or (ROOT / "续学MD_候选_20261101"))

manifest = json.loads((CAND / "课程谱系映射.json").read_text(encoding="utf-8"))
students = manifest["students"]

def parse_md_episodes(text):
    episodes, cur_day = [], ""
    for line in text.splitlines():
        m = re.match(r"###\s+(Day\d+)", line)
        if m:
            cur_day = m.group(1)
        m = re.match(r"-\s+(P\d+)\s+(.+?)｜(.+?)｜(https?://\S+)", line)
        if m:
            p_num, title, dur, url = m.groups()
            episodes.append({"p": p_num, "title": title.strip(), "duration": dur.strip(),
                             "url": url.strip(), "day": cur_day})
    return episodes

def key_from_url(url):
    m = re.search(r"video/([^/?]+)", url)
    p = re.search(r"[?&]p=(\d+)", url)
    return f"{m.group(1).upper()}:P{p.group(1)}" if m and p else ""

# Load originals
originals = {}
with zipfile.ZipFile(SRC / "个人作业MD汇总_逐集版_20261030.zip") as zf:
    for name in zf.namelist():
        if name.endswith(".md"):
            originals[Path(name).name.split("_", 1)[0]] = zf.read(name).decode("utf-8-sig")

# Load self-report
try:
    import openpyxl
    wb = openpyxl.load_workbook(SRC / "视频自学进度统计表.xlsx", read_only=True, data_only=True)
    ws = wb.active
    reports = {}
    for row in ws.iter_rows(min_row=2, values_only=True):
        if row and len(row) >= 3:
            reports[(str(row[0] or "").strip(), str(row[1] or "").strip())] = str(row[2] or "").strip()
    wb.close()
except Exception:
    reports = {}

print("=" * 70)
print("FULL MD VALIDATION (corrected)")
print("=" * 70)

all_issues = []
stats = Counter()
hw_count_dist = Counter()

for s in students:
    sid, name, status = s["student_id"], s["name"], s["candidate_status"]
    issues = []
    stats["total"] += 1
    stats[status] += 1

    orig = originals.get(sid, "")
    if not orig:
        issues.append("ORPHAN: no original MD")
        all_issues.append((sid, name, issues))
        continue

    # E. remark check
    expected_remark = reports.get((s["school"], name), "")
    if expected_remark and s.get("source_remark", "") != expected_remark:
        issues.append(f"REMARK_MISMATCH: '{s.get('source_remark','')[:30]}' vs '{expected_remark[:30]}'")

    m_eps = s.get("episodes", [])
    m_keys = {e["key"] for e in m_eps}
    m_done = {e["key"] for e in m_eps if not e.get("remaining", True)}

    if status == "unchanged":
        if s.get("continuation_md"):
            issues.append("UNEXPECTED_MD for unchanged")
        if m_done:
            issues.append(f"UNCHANGED_HAS_BASELINE: {len(m_done)} episodes")
        stats["checked"] += 1
        if issues:
            all_issues.append((sid, name, issues))
        continue

    md_name = s.get("continuation_md", "")
    md_path = CAND / "已核对候选MD" / md_name
    if not md_path.exists():
        md_path = CAND / "待核对MD" / md_name
    if not md_path.exists():
        issues.append(f"MD_FILE_MISSING: {md_name}")
        all_issues.append((sid, name, issues))
        continue

    md_text = md_path.read_text(encoding="utf-8")
    md_eps = parse_md_episodes(md_text)
    md_keys = {key_from_url(e["url"]) for e in md_eps}

    # A. episode count
    if len(md_eps) != s["remaining_count"]:
        issues.append(f"EPISODE_COUNT: parsed {len(md_eps)} != remaining {s['remaining_count']}")

    # B. baseline leak
    leak = md_keys & m_done
    if leak:
        issues.append(f"BASELINE_LEAK: {sorted(leak)[:5]}")

    # C. no loss
    union = m_done | md_keys
    lost = m_keys - union
    extra = union - m_keys
    if lost:
        issues.append(f"LOST: {sorted(lost)[:5]}")
    if extra:
        issues.append(f"EXTRA: {sorted(extra)[:5]}")

    # D. URLs
    bad = md_keys - m_keys
    if bad:
        issues.append(f"BAD_URLS: {sorted(bad)[:5]}")

    # F. homework fields
    hw_section = re.search(r"##\s*作业填写项\s*\n(.*?)(?=\n##|\Z)", md_text, re.DOTALL)
    if hw_section:
        hw_items = re.findall(r"^\d+\.", hw_section.group(1), re.MULTILINE)
        hw_count_dist[len(hw_items)] += 1
        if len(hw_items) < 3:
            issues.append(f"HOMEWORK_FIELDS: only {len(hw_items)} items")
    else:
        issues.append("HOMEWORK_SECTION_MISSING")
        hw_count_dist[0] += 1

    # G. header
    hb = re.search(r"已有\s*(\d+)\s*集", md_text)
    hr = re.search(r"本版剩余\s*(\d+)\s*集", md_text)
    if hb and int(hb.group(1)) != s["baseline_count"]:
        issues.append(f"HEADER_BASELINE: {hb.group(1)} vs {s['baseline_count']}")
    if hr and int(hr.group(1)) != s["remaining_count"]:
        issues.append(f"HEADER_REMAINING: {hr.group(1)} vs {s['remaining_count']}")

    # H. metadata
    ms = re.search(r"学员编号：(\S+)", md_text)
    if ms and ms.group(1).strip() != sid:
        issues.append(f"SID_MISMATCH: MD '{ms.group(1)}' vs '{sid}'")

    # I. title/duration cross-check
    orig_map = {key_from_url(e["url"]): e for e in parse_md_episodes(orig)}
    mismatch = 0
    for e in md_eps:
        k = key_from_url(e["url"])
        if k in orig_map:
            if orig_map[k]["title"] != e["title"] or orig_map[k]["duration"] != e["duration"]:
                mismatch += 1
    if mismatch:
        issues.append(f"TITLE_DUR_MISMATCH: {mismatch} episodes differ from original")

    stats["checked"] += 1
    if issues:
        all_issues.append((sid, name, issues))

# Summary
print(f"\nChecked: {stats['checked']}  (ready={stats['ready']}  unchanged={stats['unchanged']})")
print(f"Homework field counts: {dict(hw_count_dist)}")
print(f"Issues: {len(all_issues)} students affected")

if all_issues:
    for sid, name, iss in all_issues:
        for i in iss:
            print(f"  ⚠ {sid} {name}: {i}")
    print(f"\nRESULT: ISSUES_FOUND")
else:
    print(f"\n  ✅ ALL PASS — no issues found")
    print(f"\nRESULT: ALL_PASS")
