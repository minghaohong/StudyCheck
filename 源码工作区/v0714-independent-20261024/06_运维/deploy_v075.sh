#!/usr/bin/env bash
set -euo pipefail

new_release=/srv/studycheck/releases/sc-20261022-007
old_release=/srv/studycheck/releases/sc-20261022-006
stage=/home/ubuntu/sc-stage-v075

if [[ -e "$new_release" ]]; then
  echo "release already exists: $new_release" >&2
  exit 2
fi

sudo -n mkdir -p "$new_release"
sudo -n cp -a /srv/studycheck/current/. "$new_release/"
sudo -n tar -xzf "$stage/studycheck-v075-backend.tar.gz" -C "$new_release/cloud_services"
printf '%s\n' 'sc-20261022-007 v0.7.5' | sudo -n tee "$new_release/RELEASE_ID" >/dev/null

sudo -n bash -c "set -a
. /srv/studycheck/secrets/staging.env
set +a
cd '$new_release/cloud_services/homework_web'
/srv/studycheck/runtime/venv/bin/python manage.py check
/srv/studycheck/runtime/venv/bin/python manage.py migrate --noinput
/srv/studycheck/runtime/venv/bin/python manage.py collectstatic --noinput"

sudo -n rsync -a --delete "$new_release/cloud_services/homework_web/staticfiles/" /var/www/studycheck-static/
sudo -n ln -sfn "$new_release" /srv/studycheck/current.new
sudo -n mv -T /srv/studycheck/current.new /srv/studycheck/current
sudo -n ln -sfn "$old_release" /srv/studycheck/previous_release.new
sudo -n mv -T /srv/studycheck/previous_release.new /srv/studycheck/previous_release
sudo -n systemctl restart studycheck-web
sleep 3

if ! curl -fsS http://127.0.0.1:18800/health/ | grep -q '"degraded": false'; then
  sudo -n ln -sfn "$old_release" /srv/studycheck/current.new
  sudo -n mv -T /srv/studycheck/current.new /srv/studycheck/current
  sudo -n systemctl restart studycheck-web
  echo ROLLED_BACK >&2
  exit 1
fi

readlink -f /srv/studycheck/current
curl -fsS http://127.0.0.1:18800/health/
