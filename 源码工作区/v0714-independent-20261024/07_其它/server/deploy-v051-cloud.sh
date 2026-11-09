#!/usr/bin/env bash
set -euo pipefail

base=/srv/studycheck
release_id=sc-20261020-001
candidate="$base/releases/$release_id"
archive=/tmp/studycheck-v051-cloud.tar.gz
backup="$base/backups/pre-$release_id"
previous="$(sudo readlink -f "$base/current")"

if [ ! -f "$archive" ]; then
  echo "missing archive: $archive" >&2
  exit 2
fi
if [ -e "$candidate" ]; then
  echo "candidate already exists: $candidate" >&2
  exit 3
fi

sudo install -d -o studycheck-deploy -g studycheck-deploy -m 0750 "$backup"
for name in accounts.sqlite3 review_results.sqlite3 learning_sessions.db; do
  if sudo test -f "$base/runtime/data/$name"; then
    sudo cp -a "$base/runtime/data/$name" "$backup/$name"
  fi
done

sudo cp -a "$previous" "$candidate"
sudo tar -xzf "$archive" -C "$candidate"
sudo chown -R studycheck-deploy:studycheck-deploy "$candidate"

sudo -u studycheck-deploy bash -c "
  set -euo pipefail
  cd '$candidate/cloud_services/homework_web'
  set -a
  . '$base/secrets/staging.env'
  set +a
  '$base/runtime/venv/bin/python' manage.py check
  '$base/runtime/venv/bin/python' manage.py test dashboard.tests dashboard.tests_teacher_api dashboard.tests_assignment_delivery -v 1
  '$base/runtime/venv/bin/python' manage.py collectstatic --noinput
"

rollback() {
  sudo ln -sfn "$previous" "$base/current"
  sudo systemctl restart studycheck-receiver.service studycheck-web.service
}
trap rollback ERR

sudo ln -sfn "$candidate" "$base/current"
sudo systemctl restart studycheck-receiver.service studycheck-web.service
sleep 2
curl -fsS http://127.0.0.1:18800/health/
curl -fsS http://127.0.0.1:18790/api/health
sudo systemctl is-active --quiet studycheck-web.service
sudo systemctl is-active --quiet studycheck-receiver.service
trap - ERR

echo
echo "activated=$release_id"
echo "previous=$previous"
echo "backup=$backup"
