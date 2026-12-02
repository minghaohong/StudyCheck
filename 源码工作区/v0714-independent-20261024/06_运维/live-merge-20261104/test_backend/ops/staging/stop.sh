#!/usr/bin/env bash
set -Eeuo pipefail
OPS_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=lib.sh
source "$OPS_DIR/lib.sh"
load_env
stop_pid_file web "$RUN_DIR/web.pid"
stop_pid_file receiver "$RUN_DIR/receiver.pid"
