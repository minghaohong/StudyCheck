#!/usr/bin/env bash
set -Eeuo pipefail
OPS_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=lib.sh
source "$OPS_DIR/lib.sh"
load_env

"$VENV_DIR/bin/python" - "$STUDYCHECK_BIND_HOST" "$STUDYCHECK_RECEIVER_PORT" "$STUDYCHECK_WEB_PORT" <<'PY'
import json, sys, urllib.request
host, receiver_port, web_port = sys.argv[1:]
checks = [
    ("receiver", f"http://{host}:{receiver_port}/api/health", "review-result-receiver"),
    ("web", f"http://{host}:{web_port}/health/", "homework_web"),
]
for name, url, expected_service in checks:
    with urllib.request.urlopen(url, timeout=5) as response:
        body = response.read().decode("utf-8")
        if response.status != 200:
            raise SystemExit(f"{name}: HTTP {response.status}")
        payload = json.loads(body)
        if payload.get("service") != expected_service or not (payload.get("ok") or payload.get("success")):
            raise SystemExit(f"{name}: invalid health payload")
        print(f"{name} PASS {url}")
PY
