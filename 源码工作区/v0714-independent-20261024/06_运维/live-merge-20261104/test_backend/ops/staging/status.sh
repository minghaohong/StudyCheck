#!/usr/bin/env bash
set -Eeuo pipefail
OPS_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=lib.sh
source "$OPS_DIR/lib.sh"
load_env

result=0
for entry in "receiver:$RUN_DIR/receiver.pid" "web:$RUN_DIR/web.pid"; do
  name="${entry%%:*}"
  pid_file="${entry#*:}"
  if pid_is_running "$pid_file"; then
    printf '%s RUNNING pid=%s\n' "$name" "$(cat -- "$pid_file")"
  else
    printf '%s STOPPED\n' "$name"
    result=1
  fi
done
printf 'runtime=%s\n' "$RUNTIME_REAL"
exit "$result"
