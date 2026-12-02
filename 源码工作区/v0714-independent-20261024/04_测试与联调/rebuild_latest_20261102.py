"""按后端最新进度重算续学 MD（教师 2026-11-02 口径：后端更新取后端，否则按汇报）。"""

from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import build_continuation_md as B  # noqa: E402

ROOT = Path(__file__).resolve().parent
LATEST_DB = ROOT / "studycheck-cloud-latest-20261102.sqlite3"
OUT = ROOT / "续学MD_候选_20261102"

manifest = B.build(cloud_db=LATEST_DB, output_dir=OUT)
(ROOT / "manifest_20261102.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=1), encoding="utf-8")

students = manifest["students"]
ready = sum(1 for s in students if s.get("candidate_status") == "ready")
hold = sum(1 for s in students if s.get("candidate_status") != "ready")
target = sum(s["target_count"] for s in students)
baseline = sum(s["baseline_count"] for s in students)
print(json.dumps({
    "students": len(students), "ready": ready, "hold": hold,
    "target": target, "baseline": baseline, "continuation": target - baseline,
}, ensure_ascii=False))
