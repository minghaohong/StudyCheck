#!/usr/bin/env bash
set -Eeuo pipefail
OPS_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=lib.sh
source "$OPS_DIR/lib.sh"
load_env
create_runtime_dirs
[[ -x "$VENV_DIR/bin/python" ]] || die "Runtime is not prepared. Run prepare.sh."

for port in "$STUDYCHECK_RECEIVER_PORT" "$STUDYCHECK_WEB_PORT"; do
  if python3 - "$STUDYCHECK_BIND_HOST" "$port" <<'PY'
import socket, sys
s = socket.socket()
try:
    s.bind((sys.argv[1], int(sys.argv[2])))
except OSError:
    raise SystemExit(1)
finally:
    s.close()
PY
  then :; else die "Port already in use: $STUDYCHECK_BIND_HOST:$port"; fi
done

export STUDYCHECK_BIND_HOST STUDYCHECK_RECEIVER_PORT DATA_DIR RECEIVER_API_TOKEN RECEIVER_ADMIN_TOKEN RECEIVER_CONFIG
"$VENV_DIR/bin/python" - <<'PY'
import json, os
from pathlib import Path
path = Path(os.environ["RECEIVER_CONFIG"])
try:
    previous = json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}
except (OSError, ValueError, TypeError):
    previous = {}
cfg = {
    "host": os.environ["STUDYCHECK_BIND_HOST"],
    "port": int(os.environ["STUDYCHECK_RECEIVER_PORT"]),
    "database_path": str(Path(os.environ["DATA_DIR"]) / "review_results.sqlite3"),
    "submission_files_dir": str(Path(os.environ["DATA_DIR"]) / "submission_files"),
    "api_token": os.environ["RECEIVER_API_TOKEN"],
    "admin_token": os.environ["RECEIVER_ADMIN_TOKEN"],
    "auto_close_after_final": False,
    "auto_close_time": "10:00",
    "auto_close_check_interval_seconds": 300,
    "teacher_feedback_db_path": str(Path(os.environ["DATA_DIR"]) / "accounts.sqlite3"),
}
# Retain explicitly supported older desktop tokens across a release restart.
legacy = str(previous.get("legacy_api_token") or "").strip()
tokens = [str(value).strip() for value in previous.get("api_tokens") or [] if str(value).strip()]
if legacy:
    cfg["legacy_api_token"] = legacy
for value in (cfg["api_token"], legacy):
    if value and value not in tokens:
        tokens.append(value)
if tokens:
    cfg["api_tokens"] = tokens
path.write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")
path.chmod(0o600)
PY

if pid_is_running "$RUN_DIR/receiver.pid" || pid_is_running "$RUN_DIR/web.pid"; then
  die "A staging process is already running. Use status.sh."
fi

nohup "$VENV_DIR/bin/python" "$PROJECT_ROOT/receiver/receiver_server.py" --config "$RECEIVER_CONFIG" \
  >>"$LOG_DIR/receiver.log" 2>&1 &
echo "$!" > "$RUN_DIR/receiver.pid"

export DJANGO_DEBUG DJANGO_ALLOWED_HOSTS DJANGO_SECRET_KEY
export DJANGO_DATABASE_PATH="$DATA_DIR/accounts.sqlite3"
export REVIEW_DATABASE_PATH="$DATA_DIR/review_results.sqlite3"
export SUBMISSION_FILES_DIR="$DATA_DIR/submission_files"
export DJANGO_STATIC_ROOT="$STATIC_DIR"
export COLLAB_UPLOAD_DIR
export COLLAB_ALLOWED_UPLOADERS

cd -- "$PROJECT_ROOT/homework_web"
nohup "$VENV_DIR/bin/gunicorn" homework_web.wsgi:application \
  --bind "$STUDYCHECK_BIND_HOST:$STUDYCHECK_WEB_PORT" --workers 2 --timeout 60 \
  --access-logfile "$LOG_DIR/web-access.log" --error-logfile "$LOG_DIR/web-error.log" \
  >>"$LOG_DIR/web-launch.log" 2>&1 &
echo "$!" > "$RUN_DIR/web.pid"

for _ in {1..30}; do
  if "$OPS_DIR/smoke-test.sh" >/dev/null 2>&1; then
    printf 'StudyCheck staging started\nReceiver: http://%s:%s/api/health\nWeb: http://%s:%s/health/\n' \
      "$STUDYCHECK_BIND_HOST" "$STUDYCHECK_RECEIVER_PORT" "$STUDYCHECK_BIND_HOST" "$STUDYCHECK_WEB_PORT"
    exit 0
  fi
  sleep 0.5
done

printf 'Startup health check failed. Recent logs:\n' >&2
tail -n 30 "$LOG_DIR/receiver.log" "$LOG_DIR/web-error.log" 2>/dev/null >&2 || true
"$OPS_DIR/stop.sh" || true
exit 1
