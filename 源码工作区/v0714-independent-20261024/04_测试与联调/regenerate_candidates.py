"""Regenerate the candidate continuation MDs from the preserved source copies."""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(r"C:\Users\hong2\Documents\ChatGPT\学习实验平台开发\work\v0714-independent-20261024\04_测试与联调")
sys.path.insert(0, str(ROOT))
from build_continuation_md import build  # noqa: E402

SRC = ROOT / "源数据备份_20261101"
result = build(source_zip=SRC / "个人作业MD汇总_逐集版_20261030.zip",
               selection_xlsx=SRC / "课程选择.xlsx",
               report_xlsx=SRC / "视频自学进度统计表.xlsx",
               cloud_db=ROOT / "studycheck-lineage-review-final-20261101.sqlite3",
               output_dir=ROOT / "续学MD_候选_20261101")
print(json.dumps({
    "students": len(result["students"]),
    "target_total": sum(x["target_count"] for x in result["students"]),
    "baseline_total": sum(x["baseline_count"] for x in result["students"]),
    "ready": sum(1 for x in result["students"] if x["candidate_status"] == "ready"),
    "review_required": sum(1 for x in result["students"] if x["candidate_status"] == "review_required"),
    "unchanged": sum(1 for x in result["students"] if x["candidate_status"] == "unchanged"),
    "with_issues": sum(1 for x in result["students"] if x["issues"]),
    "unmatched": len(result["unmatched_report_people"]),
}, ensure_ascii=False, indent=2))
