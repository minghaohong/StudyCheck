"""Read-only diff of the regenerated manifest against the pre-change backup."""

from __future__ import annotations

import json
from pathlib import Path

ROOT = Path(r"C:\Users\hong2\Documents\ChatGPT\学习实验平台开发\work\v0714-independent-20261024\04_测试与联调")
OLD = ROOT / "续学MD_候选_20261101_旧版备份_20261101T2305" / "课程谱系映射.json"
NEW = ROOT / "续学MD_候选_20261101" / "课程谱系映射.json"

old = {s["student_id"]: s for s in json.loads(OLD.read_text(encoding="utf-8"))["students"]}
new = {s["student_id"]: s for s in json.loads(NEW.read_text(encoding="utf-8"))["students"]}

print(f"{'ID':10s} {'姓名':8s} {'基线':>12s} {'剩余':>12s} {'状态':>24s} {'依据':>32s}  变化")
changed = []
for sid in sorted(old):
    o, n = old[sid], new[sid]
    delta = n["baseline_count"] - o["baseline_count"]
    status = f"{o['candidate_status']}->{n['candidate_status']}" if o["candidate_status"] != n["candidate_status"] else n["candidate_status"]
    basis = f"{o['basis']}->{n['basis']}" if o["basis"] != n["basis"] else n["basis"]
    notes = []
    if delta:
        added = {e["key"]: e["baseline_source"] for e in n["episodes"] if e.get("baseline_source")}
        removed = [e["key"] for e in o["episodes"] if e.get("baseline_source") and not next(
            (x for x in n["episodes"] if x["key"] == e["key"] and x.get("baseline_source")), None)]
        notes.append(f"基线{delta:+d}")
        if removed:
            notes.append(f"丢失{len(removed)}集:{removed[:4]}")
    if o["candidate_status"] != n["candidate_status"]:
        notes.append(f"状态{status}")
    if o["issues"] != n["issues"]:
        notes.append(f"issues:{len(o['issues'])}->{len(n['issues'])}")
    if notes:
        changed.append(sid)
        print(f"{sid:10s} {o['name']:8s} {o['baseline_count']:5d}->{n['baseline_count']:<5d} "
              f"{o['remaining_count']:5d}->{n['remaining_count']:<5d} {status:>24s} {basis:>32s}  {'; '.join(notes)}")

print(f"\n共 {len(changed)} 人发生变化 / {len(old)} 人")
print(json.dumps({
    "old_baseline_total": sum(s["baseline_count"] for s in old.values()),
    "new_baseline_total": sum(s["baseline_count"] for s in new.values()),
    "old_status": {k: sum(1 for s in old.values() if s["candidate_status"] == k) for k in ("ready", "review_required", "unchanged")},
    "new_status": {k: sum(1 for s in new.values() if s["candidate_status"] == k) for k in ("ready", "review_required", "unchanged")},
    "old_with_issues": sum(1 for s in old.values() if s["issues"]),
    "new_with_issues": sum(1 for s in new.values() if s["issues"]),
}, ensure_ascii=False, indent=2))

# Guarantee nothing was lost: every previously-baselined episode is still baselined.
lost = []
for sid in sorted(old):
    before = {e["key"] for e in old[sid]["episodes"] if e.get("baseline_source")}
    after = {e["key"] for e in new[sid]["episodes"] if e.get("baseline_source")}
    if before - after:
        lost.append({"student_id": sid, "name": old[sid]["name"], "lost": sorted(before - after)})
print(f"\n基线分集丢失检查: {json.dumps(lost, ensure_ascii=False)}")
