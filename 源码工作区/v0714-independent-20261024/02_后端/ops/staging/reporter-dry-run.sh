#!/usr/bin/env bash
set -Eeuo pipefail
OPS_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=lib.sh
source "$OPS_DIR/lib.sh"
load_env
create_runtime_dirs

reporter_config="$CONFIG_DIR/reporter-dry-run.json"
export DATA_DIR PROJECT_ROOT reporter_config
"$VENV_DIR/bin/python" - <<'PY'
import json, os
from pathlib import Path
data = Path(os.environ["DATA_DIR"])
cfg = {
    "database_path": str(data / "review_results.sqlite3"),
    "poll_interval_seconds": 300,
    "limit": 100,
    "roster_csv_path": str(Path(os.environ["PROJECT_ROOT"]) / "samples" / "student_roster.csv"),
    "output_dir": str(data / "reports"),
    "report_mode": "summary",
    "wecom_send_mode": "webhook",
    "wecom_webhook_url": "",
    "mark_reported_without_webhook": False,
    "close_assignment_after_final": False,
    "delete_results_after_close": False,
}
path = Path(os.environ["reporter_config"])
path.write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")
path.chmod(0o600)
PY

exec "$VENV_DIR/bin/python" "$PROJECT_ROOT/reporter/report_worker.py" \
  --config "$reporter_config" --once --dry-run --skip-total-review
