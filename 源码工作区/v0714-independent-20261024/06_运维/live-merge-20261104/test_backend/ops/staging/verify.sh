#!/usr/bin/env bash
set -Eeuo pipefail
OPS_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=lib.sh
source "$OPS_DIR/lib.sh"
load_env
[[ -x "$VENV_DIR/bin/python" ]] || die "Runtime is not prepared. Run prepare.sh."

export DJANGO_DEBUG DJANGO_ALLOWED_HOSTS DJANGO_SECRET_KEY
export DJANGO_DATABASE_PATH="$DATA_DIR/accounts.sqlite3"
export REVIEW_DATABASE_PATH="$DATA_DIR/review_results.sqlite3"
export SUBMISSION_FILES_DIR="$DATA_DIR/submission_files"
export DJANGO_STATIC_ROOT="$STATIC_DIR"
export COLLAB_UPLOAD_DIR
export COLLAB_ALLOWED_UPLOADERS

cd -- "$PROJECT_ROOT/homework_web"
"$VENV_DIR/bin/python" manage.py check
"$VENV_DIR/bin/python" manage.py test accounts dashboard -v 1
"$OPS_DIR/smoke-test.sh"
printf 'LOCAL_STAGING_VERIFICATION_PASS\n'
