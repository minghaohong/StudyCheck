#!/usr/bin/env bash
set -euo pipefail
set -a
. /srv/studycheck/secrets/staging.env
set +a
cd /srv/studycheck/releases/sc-20261104-065-v0916-align/cloud_services/homework_web
/srv/studycheck/runtime/venv/bin/python manage.py check
