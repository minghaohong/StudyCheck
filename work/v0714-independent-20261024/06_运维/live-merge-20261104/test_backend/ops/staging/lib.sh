#!/usr/bin/env bash
set -Eeuo pipefail

OPS_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_ROOT="$(cd -- "$OPS_DIR/../.." && pwd)"
ENV_FILE="${STUDYCHECK_ENV_FILE:-$OPS_DIR/.env}"

die() {
  printf 'ERROR: %s\n' "$*" >&2
  exit 1
}

load_env() {
  [[ -f "$ENV_FILE" ]] || die "Missing private config: $ENV_FILE. Run prepare.sh first."
  # This file is generated locally and must remain owned by the current user.
  # shellcheck disable=SC1090
  source "$ENV_FILE"

  : "${STUDYCHECK_BIND_HOST:=127.0.0.1}"
  : "${STUDYCHECK_RECEIVER_PORT:=18790}"
  : "${STUDYCHECK_WEB_PORT:=18800}"
  : "${STUDYCHECK_RUNTIME_DIR:=${XDG_DATA_HOME:-$HOME/.local/share}/studycheck-staging}"
  : "${STUDYCHECK_RELEASE_ID:=local-v1}"
  : "${COLLAB_UPLOAD_DIR:=$STUDYCHECK_RUNTIME_DIR/incoming/collaboration}"
  : "${COLLAB_ALLOWED_UPLOADERS:=廖一涵,张艺钟,洪铭浩,黄恩琪,冯思语}"
  : "${DJANGO_DEBUG:=false}"
  : "${DJANGO_ALLOWED_HOSTS:=127.0.0.1,localhost}"

  [[ "$STUDYCHECK_BIND_HOST" == "127.0.0.1" ]] || die "Local baseline may only bind to 127.0.0.1"
  [[ "$STUDYCHECK_RECEIVER_PORT" =~ ^[0-9]+$ ]] || die "Invalid receiver port"
  [[ "$STUDYCHECK_WEB_PORT" =~ ^[0-9]+$ ]] || die "Invalid web port"
  [[ "$STUDYCHECK_RECEIVER_PORT" != "$STUDYCHECK_WEB_PORT" ]] || die "Ports must differ"
  [[ "$DJANGO_SECRET_KEY" != "CHANGE_ME" && ${#DJANGO_SECRET_KEY} -ge 40 ]] || die "DJANGO_SECRET_KEY is not initialized"
  [[ "$RECEIVER_API_TOKEN" != "CHANGE_ME" && ${#RECEIVER_API_TOKEN} -ge 24 ]] || die "RECEIVER_API_TOKEN is not initialized"
  [[ "$RECEIVER_ADMIN_TOKEN" != "CHANGE_ME" && ${#RECEIVER_ADMIN_TOKEN} -ge 24 ]] || die "RECEIVER_ADMIN_TOKEN is not initialized"

  RUNTIME_REAL="$(realpath -m -- "$STUDYCHECK_RUNTIME_DIR")"
  SOURCE_REAL="$(realpath -m -- "$PROJECT_ROOT")"
  [[ "$RUNTIME_REAL" != "$SOURCE_REAL" && "$RUNTIME_REAL" != "$SOURCE_REAL"/* ]] || die "Runtime data must be outside the source tree"
  [[ "$RUNTIME_REAL" != / && "$RUNTIME_REAL" != /etc && "$RUNTIME_REAL" != /var/www && "$RUNTIME_REAL" != /opt ]] || die "Unsafe runtime directory"

  DATA_DIR="$RUNTIME_REAL/data"
  CONFIG_DIR="$RUNTIME_REAL/config"
  LOG_DIR="$RUNTIME_REAL/logs"
  RUN_DIR="$RUNTIME_REAL/run"
  VENV_DIR="$RUNTIME_REAL/venv"
  STATIC_DIR="$RUNTIME_REAL/staticfiles"
  RECEIVER_CONFIG="$CONFIG_DIR/receiver.json"
}

create_runtime_dirs() {
  umask 077
  mkdir -p -- "$DATA_DIR/submission_files" "$DATA_DIR/reports" "$CONFIG_DIR" "$LOG_DIR" "$RUN_DIR" "$STATIC_DIR"
}

pid_is_running() {
  local pid_file="$1"
  [[ -s "$pid_file" ]] || return 1
  local pid
  pid="$(cat -- "$pid_file")"
  [[ "$pid" =~ ^[0-9]+$ ]] && kill -0 "$pid" 2>/dev/null
}

stop_pid_file() {
  local name="$1" pid_file="$2"
  if ! pid_is_running "$pid_file"; then
    rm -f -- "$pid_file"
    printf '%s already stopped\n' "$name"
    return 0
  fi
  local pid
  pid="$(cat -- "$pid_file")"
  kill "$pid"
  for _ in {1..20}; do
    if ! kill -0 "$pid" 2>/dev/null; then
      rm -f -- "$pid_file"
      printf '%s stopped\n' "$name"
      return 0
    fi
    sleep 0.25
  done
  printf '%s did not stop in time; sending TERM once more\n' "$name" >&2
  kill "$pid" 2>/dev/null || true
  return 1
}
