#!/usr/bin/env bash
set -Eeuo pipefail
OPS_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
ENV_FILE="${STUDYCHECK_ENV_FILE:-$OPS_DIR/.env}"

if [[ ! -f "$ENV_FILE" ]]; then
  runtime_default="${STUDYCHECK_RUNTIME_DIR_DEFAULT:-${XDG_DATA_HOME:-$HOME/.local/share}/studycheck-staging}"
  secret_key="$(python3 -c 'import secrets; print(secrets.token_urlsafe(48))')"
  api_token="$(python3 -c 'import secrets; print(secrets.token_urlsafe(32))')"
  admin_token="$(python3 -c 'import secrets; print(secrets.token_urlsafe(32))')"
  umask 077
  sed \
    -e "s|STUDYCHECK_RUNTIME_DIR=.*|STUDYCHECK_RUNTIME_DIR=$runtime_default|" \
    -e "s|DJANGO_SECRET_KEY=CHANGE_ME|DJANGO_SECRET_KEY=$secret_key|" \
    -e "s|RECEIVER_API_TOKEN=CHANGE_ME|RECEIVER_API_TOKEN=$api_token|" \
    -e "s|RECEIVER_ADMIN_TOKEN=CHANGE_ME|RECEIVER_ADMIN_TOKEN=$admin_token|" \
    "$OPS_DIR/.env.example" | tr -d '\r' > "$ENV_FILE"
  chmod 600 "$ENV_FILE"
  printf 'Created private config: %s\n' "$ENV_FILE"
fi

# shellcheck source=lib.sh
source "$OPS_DIR/lib.sh"
load_env
create_runtime_dirs

if [[ ! -x "$VENV_DIR/bin/python" ]]; then
  python3 -m venv "$VENV_DIR"
fi
"$VENV_DIR/bin/python" -m pip install --disable-pip-version-check --upgrade pip
"$VENV_DIR/bin/python" -m pip install --disable-pip-version-check -r "$PROJECT_ROOT/homework_web/requirements.txt" Pillow

export DJANGO_DEBUG DJANGO_ALLOWED_HOSTS DJANGO_SECRET_KEY
export DJANGO_DATABASE_PATH="$DATA_DIR/accounts.sqlite3"
export REVIEW_DATABASE_PATH="$DATA_DIR/review_results.sqlite3"
export SUBMISSION_FILES_DIR="$DATA_DIR/submission_files"
export DJANGO_STATIC_ROOT="$STATIC_DIR"
export COLLAB_UPLOAD_DIR
export COLLAB_ALLOWED_UPLOADERS

"$VENV_DIR/bin/python" "$PROJECT_ROOT/homework_web/manage.py" check
"$VENV_DIR/bin/python" "$PROJECT_ROOT/homework_web/manage.py" migrate --noinput
"$VENV_DIR/bin/python" "$PROJECT_ROOT/homework_web/manage.py" collectstatic --noinput --clear

printf 'Prepared isolated runtime: %s\n' "$RUNTIME_REAL"
printf 'Next: %s/start.sh\n' "$OPS_DIR"
