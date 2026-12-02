#!/usr/bin/env python3
"""重算 24 张 verify 核查表的权威结论数。

背景：docs/evidence/SC-08-verify-summary-20261201.* 与
docs/evidence/PDF_COVERAGE_20261201.* 里的汇总数字经过多轮手工改判，
彼此不一致，且与 plans/ 逐行状态对不上。本脚本以 plans/ 逐行状态为
唯一权威数据源，可在任何时点重算，供发版门禁与接管 AI 使用。

用法：
    py -3.14 scripts/verify_count.py
    py -3.14 scripts/verify_count.py --json
    py -3.14 scripts/verify_count.py --out docs/evidence/verify-count-YYYYMMDD.json

状态只允许五档：PASS / FAIL / BLOCKED / NOT RUN / N/A。
计分条 = 总条数 - N/A；通过率 = PASS / 计分条。
"""

from __future__ import annotations

import argparse
import collections
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PLANS = ROOT / "plans"
STATUSES = ("PASS", "FAIL", "BLOCKED", "NOT RUN", "N/A")
STATUS_RE = re.compile(r"^(PASS|FAIL|BLOCKED|NOT RUN|N/A)")
ROW_ID_RE = re.compile(r"^\d+[a-zA-Z]?$")


def collect() -> dict:
    counts: collections.Counter[str] = collections.Counter()
    cards: list[dict] = []
    skipped: list[dict] = []
    files = sorted(PLANS.glob("SC-*-verify.md"))
    for path in files:
        card_id = path.stem.replace("-verify", "")
        rows: collections.Counter[str] = collections.Counter()
        for lineno, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            if not line.startswith("|"):
                continue
            cells = [c.strip() for c in line.strip("|").split("|")]
            # 表格固定 7 列：# / 验收标准 / 操作 / 证据 / 结论 / 复核人 / 日期。
            # 证据列常含内嵌管道符，列数会变多，因此结论恒取倒数第 3 列。
            if len(cells) < 7 or not ROW_ID_RE.match(cells[0]):
                continue
            raw = cells[-3].replace("*", "").strip()
            match = STATUS_RE.match(raw)
            if not match:
                skipped.append({"card": card_id, "line": lineno, "raw": raw[:80]})
                continue
            rows[match.group(1)] += 1
        counts.update(rows)
        total = sum(rows.values())
        scored = total - rows["N/A"]
        cards.append({
            "card_id": card_id,
            "items_total": total,
            "PASS": rows["PASS"],
            "FAIL": rows["FAIL"],
            "BLOCKED": rows["BLOCKED"],
            "NOT_RUN": rows["NOT_RUN"],
            "N_A": rows["N/A"],
            "scored": scored,
            "pass_rate": round(rows["PASS"] / scored, 4) if scored else None,
            "card_status": (
                "N/A" if scored == 0
                else "PASS" if rows["PASS"] == scored
                else "FAIL" if rows["FAIL"] or rows["NOT_RUN"]
                else "BLOCKED"
            ),
        })
    total = sum(counts.values())
    scored = total - counts["N/A"]
    return {
        "source": "plans/SC-*-verify.md（逐行状态，唯一权威）",
        "cards_count": len(files),
        "items_total": total,
        "scored_items": scored,
        "by_status": {s: counts[s] for s in STATUSES},
        "pass_rate": round(counts["PASS"] / scored, 4) if scored else None,
        "cards": cards,
        "unparsed_rows": skipped,
    }


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--json", action="store_true", help="只输出 JSON")
    ap.add_argument("--out", type=Path, help="另存 JSON 到指定路径")
    args = ap.parse_args()
    data = collect()

    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8", newline="\n")

    if args.json:
        print(json.dumps(data, ensure_ascii=False, indent=2))
        return 0

    s = data["by_status"]
    print(f"cards={data['cards_count']}  items={data['items_total']}  scored={data['scored_items']}")
    print("  ".join(f"{k}={v}" for k, v in s.items()))
    print(f"pass_rate={data['pass_rate']}  ({s['PASS']}/{data['scored_items']})")
    if data["unparsed_rows"]:
        print(f"WARNING: {len(data['unparsed_rows'])} 行未解析出状态，请人工核对：")
        for row in data["unparsed_rows"][:10]:
            print(f"  {row['card']}:{row['line']} {row['raw']}")
    print("\n逐卡：")
    for c in data["cards"]:
        print(f"  {c['card_id']:<8} {c['items_total']:>2}  P={c['PASS']:<2} F={c['FAIL']:<2} "
              f"B={c['BLOCKED']:<2} NR={c['NOT_RUN']:<2} NA={c['N_A']:<2}  {c['card_status']}")
    return 0 if not data["unparsed_rows"] else 1


if __name__ == "__main__":
    sys.exit(main())
