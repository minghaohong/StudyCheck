#!/usr/bin/env bash
# Deploy only the reviewed resubmit-request delta into a new immutable release.
set -euo pipefail

old_rel=$(sudo -n readlink -f /srv/studycheck/current)
new_rel=/srv/studycheck/releases/sc-20261024-015
stage=/home/ubuntu/sc-resubmit-stage-20261024
backup=/srv/studycheck/backups/review_results-before-resubmit-20261024.sqlite3

[[ "$old_rel" == /srv/studycheck/releases/* ]] || { echo "unsafe current release: $old_rel" >&2; exit 2; }
[[ ! -e "$new_rel" ]] || { echo "target already exists" >&2; exit 2; }
[[ ! -e "$backup" ]] || { echo "backup already exists" >&2; exit 2; }
for file in views.py urls.py resubmit_store.py base.html teacher_resubmit_requests.html receiver_server.py; do
  [[ -s "$stage/$file" ]] || { echo "missing staged $file" >&2; exit 2; }
done

sudo -n /usr/bin/python3 -c 'import sqlite3; src=sqlite3.connect("file:/srv/studycheck/runtime/data/review_results.sqlite3?mode=ro",uri=True); dst=sqlite3.connect("/srv/studycheck/backups/review_results-before-resubmit-20261024.sqlite3"); src.backup(dst); dst.close(); src.close()'
sudo -n mkdir -p "$new_rel"
sudo -n cp -a "$old_rel/." "$new_rel/"
sudo -n install -m 644 "$stage/views.py" "$new_rel/cloud_services/homework_web/dashboard/views.py"
sudo -n install -m 644 "$stage/urls.py" "$new_rel/cloud_services/homework_web/dashboard/urls.py"
sudo -n install -m 644 "$stage/resubmit_store.py" "$new_rel/cloud_services/homework_web/dashboard/resubmit_store.py"
sudo -n install -m 644 "$stage/base.html" "$new_rel/cloud_services/homework_web/templates/base.html"
sudo -n install -m 644 "$stage/teacher_resubmit_requests.html" "$new_rel/cloud_services/homework_web/templates/dashboard/teacher_resubmit_requests.html"
sudo -n install -m 644 "$stage/receiver_server.py" "$new_rel/cloud_services/receiver/receiver_server.py"
printf '%s\n' 'sc-20261024-015 resubmit request and approval' | sudo -n tee "$new_rel/RELEASE_ID" >/dev/null

sudo -n /usr/bin/python3 -m py_compile "$new_rel/cloud_services/receiver/receiver_server.py" "$new_rel/cloud_services/homework_web/dashboard/resubmit_store.py"
sudo -n bash -c "set -a; . /srv/studycheck/secrets/staging.env; set +a; cd '$new_rel/cloud_services/homework_web'; /srv/studycheck/runtime/venv/bin/python manage.py check"

rollback() {
  echo "rollback to $old_rel" >&2
  sudo -n ln -sfn "$old_rel" /srv/studycheck/current.rollback
  sudo -n mv -T /srv/studycheck/current.rollback /srv/studycheck/current
  sudo -n systemctl restart studycheck-web studycheck-receiver
}

sudo -n ln -sfn "$new_rel" /srv/studycheck/current.next
sudo -n mv -T /srv/studycheck/current.next /srv/studycheck/current
sudo -n systemctl restart studycheck-web studycheck-receiver
sleep 3
if ! curl -fsS http://127.0.0.1:18800/health/ | grep -q '"degraded": false'; then
  rollback
  exit 1
fi
if ! curl -fsS http://127.0.0.1:18790/api/health | grep -q '"success": true'; then
  rollback
  exit 1
fi
code=$(curl -s -o /dev/null -w '%{http_code}' -X POST -H 'Content-Type: application/json' -d '{}' http://127.0.0.1:18790/api/resubmit-request)
if [[ "$code" != "401" ]]; then
  echo "resubmit route unexpected status: $code" >&2
  rollback
  exit 1
fi
sudo -n ln -sfn "$old_rel" /srv/studycheck/previous_release.next
sudo -n mv -T /srv/studycheck/previous_release.next /srv/studycheck/previous_release
echo "DEPLOY_OK current=$(sudo -n readlink -f /srv/studycheck/current) backup=$backup route=$code"
