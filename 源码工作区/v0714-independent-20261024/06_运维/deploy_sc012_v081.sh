#!/usr/bin/env bash
# 上线 sc-20261024-012（StudyCheck v0.8.1 后端）
# 关键点：
#   1. 新 release 从 current 整份复制，再整体替换 cloud_services，避免半新半旧；
#   2. migrations 与 011 完全一致，migrate 只做幂等校验，不动生产数据；
#   3. 切换后 web /health/ 与 receiver /api/status 双重探活，任一失败自动回滚到 previous_release。
set -euo pipefail

new_rel=/srv/studycheck/releases/sc-20261024-012
stage=/home/ubuntu/sc-stage-v081/studycheck-backend-v081.tar.gz
old_rel=$(sudo -n readlink -f /srv/studycheck/current)

if [[ -e "$new_rel" ]]; then
  echo "RELEASE_EXISTS: $new_rel" >&2
  exit 2
fi
[[ -f "$stage" ]] || { echo "MISSING_STAGE_TAR: $stage" >&2; exit 2; }

echo "OLD_RELEASE=$old_rel"
sudo -n mkdir -p "$new_rel"
sudo -n cp -a "$old_rel/." "$new_rel/"
sudo -n rm -rf "$new_rel/cloud_services"
sudo -n mkdir -p "$new_rel/cloud_services"
sudo -n tar -xzf "$stage" -C "$new_rel/cloud_services"
printf '%s\n' 'sc-20261024-012 v0.8.1' | sudo -n tee "$new_rel/RELEASE_ID" >/dev/null

sudo -n bash -c "set -a; . /srv/studycheck/secrets/staging.env; set +a; cd '$new_rel/cloud_services/homework_web' \
  && /srv/studycheck/runtime/venv/bin/python manage.py check \
  && /srv/studycheck/runtime/venv/bin/python manage.py migrate --noinput \
  && /srv/studycheck/runtime/venv/bin/python manage.py collectstatic --noinput"

sudo -n rsync -a --delete "$new_rel/cloud_services/homework_web/staticfiles/" /var/www/studycheck-static/

rollback() {
  echo "ROLLBACK_BEGIN" >&2
  sudo -n ln -sfn "$old_rel" /srv/studycheck/current.new
  sudo -n mv -T /srv/studycheck/current.new /srv/studycheck/current
  sudo -n systemctl restart studycheck-web studycheck-receiver
  sleep 3
  echo "ROLLBACK_DONE -> $(sudo -n readlink -f /srv/studycheck/current)" >&2
}

sudo -n ln -sfn "$new_rel" /srv/studycheck/current.new
sudo -n mv -T /srv/studycheck/current.new /srv/studycheck/current
sudo -n ln -sfn "$old_rel" /srv/studycheck/previous_release.new
sudo -n mv -T /srv/studycheck/previous_release.new /srv/studycheck/previous_release
sudo -n systemctl restart studycheck-web studycheck-receiver
sleep 4

if ! curl -fsS http://127.0.0.1:18800/health/ | grep -q '"degraded": false'; then
  echo "WEB_HEALTH_FAILED" >&2
  rollback
  exit 1
fi
echo "WEB_HEALTH_OK"

receiver_code=$(curl -s -o /dev/null -w '%{http_code}' http://127.0.0.1:18790/api/status || true)
echo "RECEIVER_STATUS_CODE=$receiver_code"
if [[ "$receiver_code" == "000" || "$receiver_code" -ge 500 ]]; then
  echo "RECEIVER_UNHEALTHY" >&2
  rollback
  exit 1
fi

echo "DEPLOY_OK"
sudo -n readlink -f /srv/studycheck/current
curl -fsS http://127.0.0.1:18800/health/
