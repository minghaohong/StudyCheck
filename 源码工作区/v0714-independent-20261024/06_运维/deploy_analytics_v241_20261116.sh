#!/usr/bin/env bash
set -euo pipefail

app=/srv/studycheck/current/cloud_services/homework_web
stage=/home/ubuntu/sc-analytics-v241-stage
analytics=/srv/studycheck/analytics-v241
secrets=/srv/studycheck/secrets
stamp=$(date +%Y%m%d-%H%M%S)
backup=/srv/studycheck/backups/analytics-v241-$stamp

test -f "$stage/dashboard/analytics_source.py"
test -f "$stage/dashboard/analytics_bridge.py"
test -f "$stage/dashboard/urls.py"
test -f "$stage/source/analytics_service/wsgi.py"

mkdir -p "$backup/dashboard"
cp -p "$app/dashboard/urls.py" "$backup/dashboard/urls.py"
cp -p "$secrets/staging.env" "$backup/staging.env"
test ! -e "$app/dashboard/analytics_source.py" || cp -p "$app/dashboard/analytics_source.py" "$backup/dashboard/"
test ! -e "$app/dashboard/analytics_bridge.py" || cp -p "$app/dashboard/analytics_bridge.py" "$backup/dashboard/"
test ! -e "$analytics" || cp -a "$analytics" "$backup/analytics-v241"
test ! -e /etc/systemd/system/studycheck-analytics.service || cp -p /etc/systemd/system/studycheck-analytics.service "$backup/"

rollback() {
  cp -p "$backup/dashboard/urls.py" "$app/dashboard/urls.py"
  cp -p "$backup/staging.env" "$secrets/staging.env"
  if test -f "$backup/dashboard/analytics_source.py"; then cp -p "$backup/dashboard/analytics_source.py" "$app/dashboard/"; else rm -f "$app/dashboard/analytics_source.py"; fi
  if test -f "$backup/dashboard/analytics_bridge.py"; then cp -p "$backup/dashboard/analytics_bridge.py" "$app/dashboard/"; else rm -f "$app/dashboard/analytics_bridge.py"; fi
  systemctl restart studycheck-web.service || true
}
trap rollback ERR

install -m 0644 "$stage/dashboard/analytics_source.py" "$app/dashboard/analytics_source.py"
install -m 0644 "$stage/dashboard/analytics_bridge.py" "$app/dashboard/analytics_bridge.py"
install -m 0644 "$stage/dashboard/urls.py" "$app/dashboard/urls.py"

mkdir -p "$analytics"
cp -a "$stage/source/." "$analytics/"
chown -R root:root "$analytics"

source_token=$(grep '^ANALYTICS_SOURCE_TOKEN=' "$secrets/staging.env" | tail -1 | cut -d= -f2- || true)
gateway_secret=$(grep '^ANALYTICS_GATEWAY_SECRET=' "$secrets/staging.env" | tail -1 | cut -d= -f2- || true)
test ${#source_token} -ge 16 || source_token=$(openssl rand -hex 32)
test ${#gateway_secret} -ge 32 || gateway_secret=$(openssl rand -hex 32)
grep -q '^ANALYTICS_SOURCE_TOKEN=' "$secrets/staging.env" || printf '\nANALYTICS_SOURCE_TOKEN=%s\n' "$source_token" >> "$secrets/staging.env"
grep -q '^ANALYTICS_GATEWAY_SECRET=' "$secrets/staging.env" || printf 'ANALYTICS_GATEWAY_SECRET=%s\n' "$gateway_secret" >> "$secrets/staging.env"
grep -q '^ANALYTICS_SERVICE_URL=' "$secrets/staging.env" || printf 'ANALYTICS_SERVICE_URL=http://127.0.0.1:18840\n' >> "$secrets/staging.env"

cat > "$secrets/analytics-v241.env" <<EOF
APP_ENV=development
SOURCE_MODE=internal_api
AUTH_MODE=trusted_gateway
HOST=127.0.0.1
PORT=18840
ANALYTICS_BASE_PATH=
SOURCE_API_BASE_URL=http://127.0.0.1:18800/internal/analytics-source
SOURCE_API_TOKEN=$source_token
SOURCE_API_BATCH_SIZE=20
TRUSTED_GATEWAY_SECRET=$gateway_secret
DEFAULT_TIMEZONE=Asia/Shanghai
CACHE_TTL_SECONDS=60
MAX_STUDENTS_PER_REQUEST=5000
EOF
chmod 600 "$secrets/analytics-v241.env" "$secrets/staging.env"

cat > /etc/systemd/system/studycheck-analytics.service <<'EOF'
[Unit]
Description=StudyCheck teacher homework analytics v2.4.1
After=network.target studycheck-web.service
Requires=studycheck-web.service

[Service]
Type=simple
User=root
WorkingDirectory=/srv/studycheck/analytics-v241
EnvironmentFile=/srv/studycheck/secrets/analytics-v241.env
ExecStart=/srv/studycheck/runtime/venv/bin/gunicorn analytics_service.wsgi:application --bind 127.0.0.1:18840 --workers 2 --threads 4 --timeout 60 --access-logfile /srv/studycheck/runtime/logs/analytics-access.log --error-logfile /srv/studycheck/runtime/logs/analytics-error.log
Restart=always
RestartSec=3

[Install]
WantedBy=multi-user.target
EOF

/srv/studycheck/runtime/venv/bin/python -m py_compile "$app/dashboard/analytics_source.py" "$app/dashboard/analytics_bridge.py"
cd "$app"
/srv/studycheck/runtime/venv/bin/python manage.py check
systemctl daemon-reload
systemctl enable studycheck-analytics.service >/dev/null
systemctl restart studycheck-web.service
systemctl restart studycheck-analytics.service
sleep 3
systemctl is-active --quiet studycheck-web.service
systemctl is-active --quiet studycheck-analytics.service
curl -fsS --max-time 10 -H "Authorization: Bearer $source_token" http://127.0.0.1:18800/internal/analytics-source/health >/dev/null
curl -fsS --max-time 15 http://127.0.0.1:18840/health >/dev/null
curl -fsS --max-time 20 http://127.0.0.1:18840/ready >/dev/null
trap - ERR
printf 'DEPLOYED backup=%s\n' "$backup"
