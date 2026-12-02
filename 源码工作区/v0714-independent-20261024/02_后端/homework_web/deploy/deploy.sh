#!/usr/bin/env bash
set -euo pipefail

APP_DIR="${APP_DIR:-/opt/cloud_services/homework_web}"
DATA_DIR="${DATA_DIR:-/opt/cloud_services/data}"
# M7(SC-06): 默认 env 与生产一致（生产用 /srv/studycheck/secrets/staging.env；可用 ENV_FILE 环境变量覆盖）。
ENV_FILE="${ENV_FILE:-/srv/studycheck/secrets/staging.env}"
SERVICE_FILE="/etc/systemd/system/homework-web.service"
NGINX_SITE="/etc/nginx/sites-available/studycheck"
REPORTER_CONFIG="${REPORTER_CONFIG:-$(dirname "${APP_DIR}")/reporter/config.json}"

# SC-09 #2: deploy backup / rollback (backup -> self-check -> auto-rollback).
# BACKUP_ROOT holds timestamped pre-deploy snapshots; each snapshot has:
#   code/        APP_DIR copy (excluding .venv, rebuilt every deploy)
#   db/          DJANGO_DATABASE_PATH + REVIEW_DATABASE_PATH copies
#   service/     installed homework-web.service + nginx site copies
# Only the latest 3 snapshots are kept (prune_backups); older ones are deleted.
BACKUP_ROOT="${BACKUP_ROOT:-/srv/studycheck/backups/deploy}"
DEPLOY_BACKUP_DIR=""

backup_deploy() {
    local ts
    ts="$(date +%Y%m%d-%H%M%S)"
    DEPLOY_BACKUP_DIR="${BACKUP_ROOT}/deploy-${ts}"
    install -d -m 700 "${DEPLOY_BACKUP_DIR}/code" "${DEPLOY_BACKUP_DIR}/db" "${DEPLOY_BACKUP_DIR}/service"
    echo "Backing up current deployment to ${DEPLOY_BACKUP_DIR} ..."
    # Code: copy APP_DIR except .venv (rebuilt every deploy, large and useless to back up).
    if command -v rsync >/dev/null 2>&1; then
        rsync -a --exclude='.venv' "${APP_DIR}/" "${DEPLOY_BACKUP_DIR}/code/"
    else
        cp -a "${APP_DIR}/." "${DEPLOY_BACKUP_DIR}/code/"
        rm -rf "${DEPLOY_BACKUP_DIR}/code/.venv"
    fi
    # Databases: copy the two sqlite files if they exist (best effort; missing is only a warning).
    local db_path review_path
    db_path="${DJANGO_DATABASE_PATH:-${DATA_DIR}/homework_web.db}"
    review_path="${REVIEW_DATABASE_PATH:-${DATA_DIR}/review_results.db}"
    for f in "${db_path}" "${review_path}"; do
        if [[ -f "${f}" ]]; then
            cp -a "${f}" "${DEPLOY_BACKUP_DIR}/db/"
        else
            echo "Warning: database file not found, skipped in backup: ${f}" >&2
        fi
    done
    # Installed service + nginx configs (so rollback can restore them too).
    [[ -f "${SERVICE_FILE}" ]] && cp -a "${SERVICE_FILE}" "${DEPLOY_BACKUP_DIR}/service/"
    [[ -f "${NGINX_SITE}" ]] && cp -a "${NGINX_SITE}" "${DEPLOY_BACKUP_DIR}/service/"
    echo "Backup complete: ${DEPLOY_BACKUP_DIR}"
}

rollback_deploy() {
    if [[ -z "${DEPLOY_BACKUP_DIR}" || ! -d "${DEPLOY_BACKUP_DIR}" ]]; then
        echo "No pre-deploy backup available; cannot roll back." >&2
        return 1
    fi
    echo "Restoring code, databases and configs from ${DEPLOY_BACKUP_DIR} ..."
    cp -a "${DEPLOY_BACKUP_DIR}/code/." "${APP_DIR}/"
    local db_path review_path
    db_path="${DJANGO_DATABASE_PATH:-${DATA_DIR}/homework_web.db}"
    review_path="${REVIEW_DATABASE_PATH:-${DATA_DIR}/review_results.db}"
    [[ -f "${DEPLOY_BACKUP_DIR}/db/$(basename "${db_path}")" ]] && cp -a "${DEPLOY_BACKUP_DIR}/db/$(basename "${db_path}")" "${db_path}"
    [[ -f "${DEPLOY_BACKUP_DIR}/db/$(basename "${review_path}")" ]] && cp -a "${DEPLOY_BACKUP_DIR}/db/$(basename "${review_path}")" "${review_path}"
    [[ -f "${DEPLOY_BACKUP_DIR}/service/homework-web.service" ]] && install -m 644 "${DEPLOY_BACKUP_DIR}/service/homework-web.service" "${SERVICE_FILE}"
    [[ -f "${DEPLOY_BACKUP_DIR}/service/nginx-studycheck.conf" ]] && install -m 644 "${DEPLOY_BACKUP_DIR}/service/nginx-studycheck.conf" "${NGINX_SITE}"
    if [[ -f "${db_path}" ]]; then chown www-data:www-data "${db_path}"; fi
    if [[ -f "${review_path}" ]]; then chown root:www-data "${review_path}"; chmod 640 "${review_path}"; fi
    echo "Rollback restore complete."
}

prune_backups() {
    # Keep the latest 3 deploy snapshots; delete older ones. Never touch other
    # files under the backup parent (manual .bak files and history stay put).
    # Sort by NAME, not mtime: the name deploy-YYYYMMDD-HHMMSS sorts
    # chronologically as a plain string, so reverse-alphabetical == newest
    # first, deterministically (mtime can be fooled by a touched directory).
    if [[ ! -d "${BACKUP_ROOT}" ]]; then return 0; fi
    local keep=3 count=0
    while IFS= read -r dir; do
        count=$((count + 1))
        if [[ "${count}" -gt "${keep}" ]]; then
            echo "Pruning old deploy backup: ${dir}"
            rm -rf "${dir}"
        fi
    done < <(printf '%s\n' "${BACKUP_ROOT}"/deploy-* 2>/dev/null | sort -r || true)
}


if [[ "${EUID}" -ne 0 ]]; then
    echo "Run this script as root." >&2
    exit 1
fi

for required_file in \
    "${APP_DIR}/manage.py" \
    "${APP_DIR}/requirements.txt" \
    "${APP_DIR}/deploy/homework-web.service" \
    "${APP_DIR}/deploy/nginx-studycheck.conf"; do
    if [[ ! -f "${required_file}" ]]; then
        echo "Missing required file: ${required_file}" >&2
        exit 1
    fi
done

export DEBIAN_FRONTEND=noninteractive
apt-get update
apt-get install -y python3 python3-pip python3-venv nginx curl

install -d -o root -g www-data -m 770 "${DATA_DIR}"

if [[ ! -f "${ENV_FILE}" ]]; then
    secret_key="$(python3 -c 'import secrets; print(secrets.token_urlsafe(64))')"
    install -m 600 /dev/null "${ENV_FILE}"
    cat > "${ENV_FILE}" <<EOF
DJANGO_SECRET_KEY=${secret_key}
DJANGO_DEBUG=false
DJANGO_ALLOWED_HOSTS=studycheck.duckdns.org,8.138.190.193,127.0.0.1
DJANGO_CSRF_TRUSTED_ORIGINS=http://8.138.190.193:8800
DJANGO_FORCE_HTTPS=false
DJANGO_DATABASE_PATH=${DATA_DIR}/homework_web.db
REVIEW_DATABASE_PATH=${DATA_DIR}/review_results.db
EOF
    echo "Created ${ENV_FILE}."
fi

set -a
# shellcheck disable=SC1090
source "${ENV_FILE}"
set +a

# SC-09 #2: snapshot the running deployment BEFORE venv/pip/migrate change anything,
# so a failed health check can roll back to exactly this state.
backup_deploy

python3 -m venv "${APP_DIR}/.venv"
"${APP_DIR}/.venv/bin/python" -m pip install --upgrade pip
"${APP_DIR}/.venv/bin/python" -m pip install -r "${APP_DIR}/requirements.txt"

if [[ -f "${REPORTER_CONFIG}" ]]; then
    "${APP_DIR}/.venv/bin/python" - "${REPORTER_CONFIG}" <<'PY'
import json
import sys
from pathlib import Path

path = Path(sys.argv[1])
with path.open("r", encoding="utf-8") as handle:
    config = json.load(handle)
config["delete_results_after_close"] = False
with path.open("w", encoding="utf-8") as handle:
    json.dump(config, handle, ensure_ascii=False, indent=2)
    handle.write("\n")
PY
    echo "Updated ${REPORTER_CONFIG}: delete_results_after_close=false."
fi

cd "${APP_DIR}"
"${APP_DIR}/.venv/bin/python" manage.py check
# M7(SC-06): 部署检查。check 默认只在 ERROR 级别失败，警告不中断部署。
# 注意：当前部署仍为 HTTP（DJANGO_FORCE_HTTPS=false，nginx 8800 端口），
# check --deploy 会报 W004/W008/W012/W016 四项警告，属已知可接受项；
# 改为 HTTPS 后应把这四项清零。
"${APP_DIR}/.venv/bin/python" manage.py check --deploy
"${APP_DIR}/.venv/bin/python" manage.py migrate --noinput
"${APP_DIR}/.venv/bin/python" manage.py collectstatic --noinput

database_path="${DJANGO_DATABASE_PATH:-${DATA_DIR}/homework_web.db}"
if [[ -f "${database_path}" ]]; then
    chown www-data:www-data "${database_path}"
fi

review_database_path="${REVIEW_DATABASE_PATH:-${DATA_DIR}/review_results.db}"
if [[ -f "${review_database_path}" ]]; then
    chown root:www-data "${review_database_path}"
    chmod 640 "${review_database_path}"
else
    echo "Warning: review database not found at ${review_database_path}." >&2
fi

install -m 644 "${APP_DIR}/deploy/homework-web.service" "${SERVICE_FILE}"
install -m 644 "${APP_DIR}/deploy/nginx-studycheck.conf" "${NGINX_SITE}"
ln -sfn "${NGINX_SITE}" /etc/nginx/sites-enabled/studycheck
rm -f /etc/nginx/sites-enabled/default

nginx -t
systemctl daemon-reload
systemctl enable --now homework-web.service
systemctl restart homework-web.service
systemctl enable --now nginx.service
systemctl reload nginx.service

# SC-09 #2: health check with auto-rollback. If /health/ fails after the
# deploy, restore the pre-deploy backup, restart, and re-check.
if curl --fail --silent --show-error http://127.0.0.1:8000/health/ && \
   curl --fail --silent --show-error --header "Host: 8.138.190.193" http://127.0.0.1:8800/health/; then
    echo
    echo "Homework web deployment completed."
    prune_backups
else
    echo "Health check FAILED after deploy; rolling back to pre-deploy backup." >&2
    rollback_deploy
    systemctl daemon-reload
    systemctl restart homework-web.service
    if curl --fail --silent --show-error http://127.0.0.1:8000/health/; then
        echo "Rollback succeeded; service is healthy on the previous version." >&2
        exit 2
    fi
    echo "Rollback health check ALSO failed; manual intervention required." >&2
    exit 3
fi
