#!/usr/bin/env bash
set -euo pipefail

expected=/srv/studycheck/releases/sc-20261028-044-resubmit-network-fix
candidate=/srv/studycheck/releases/sc-20261028-045-renewal-snapshot
stage=/home/ubuntu/sc-renewal-stage-20261028
backup=/srv/studycheck/backups/review_results-before-renewal-20261028.sqlite3
current=$(sudo -n readlink -f /srv/studycheck/current)
[[ "$current" == "$expected" ]] || { echo "current release changed: $current" >&2; exit 2; }
[[ ! -e "$candidate" && ! -e "$backup" ]] || { echo "candidate or backup already exists" >&2; exit 2; }
for file in receiver_server.py resubmit_store.py teacher_resubmit_requests.html; do
  [[ -s "$stage/$file" ]] || { echo "missing staged $file" >&2; exit 2; }
done

sudo -n /usr/bin/python3 -c 'import sqlite3; src=sqlite3.connect("file:/srv/studycheck/runtime/data/review_results.sqlite3?mode=ro",uri=True); dst=sqlite3.connect("/srv/studycheck/backups/review_results-before-renewal-20261028.sqlite3"); src.backup(dst); dst.close(); src.close()'
sudo -n mkdir -p "$candidate"
sudo -n cp -a "$current/." "$candidate/"
sudo -n install -m 644 "$stage/receiver_server.py" "$candidate/cloud_services/receiver/receiver_server.py"
sudo -n install -m 644 "$stage/resubmit_store.py" "$candidate/cloud_services/homework_web/dashboard/resubmit_store.py"
sudo -n install -m 644 "$stage/teacher_resubmit_requests.html" "$candidate/cloud_services/homework_web/templates/dashboard/teacher_resubmit_requests.html"
printf '%s\n' 'sc-20261028-045 renewal snapshot and requested duration' | sudo -n tee "$candidate/RELEASE_ID" >/dev/null

sudo -n /usr/bin/python3 -m py_compile "$candidate/cloud_services/receiver/receiver_server.py" "$candidate/cloud_services/homework_web/dashboard/resubmit_store.py"
sudo -n bash -c "set -a; . /srv/studycheck/secrets/staging.env; set +a; cd '$candidate/cloud_services/homework_web'; /srv/studycheck/runtime/venv/bin/python manage.py check"

rollback() {
  sudo -n ln -sfn "$current" /srv/studycheck/current.rollback
  sudo -n mv -T /srv/studycheck/current.rollback /srv/studycheck/current
  sudo -n systemctl restart studycheck-web studycheck-receiver
}

sudo -n ln -sfn "$candidate" /srv/studycheck/current.next
sudo -n mv -T /srv/studycheck/current.next /srv/studycheck/current
sudo -n systemctl restart studycheck-web studycheck-receiver
sleep 3
if ! curl -fsS http://127.0.0.1:18800/health/ | grep -q '"degraded": false'; then rollback; exit 1; fi
if ! curl -fsS http://127.0.0.1:18790/api/health | grep -q '"success": true'; then rollback; exit 1; fi
code=$(curl -s -o /dev/null -w '%{http_code}' -X POST -H 'Content-Type: application/json' -d '{}' http://127.0.0.1:18790/api/resubmit-request)
if [[ "$code" != "401" ]]; then rollback; echo "unexpected route status: $code" >&2; exit 1; fi
sudo -n ln -sfn "$current" /srv/studycheck/previous_release.next
sudo -n mv -T /srv/studycheck/previous_release.next /srv/studycheck/previous_release
echo "DEPLOY_OK current=$(sudo -n readlink -f /srv/studycheck/current) previous=$current backup=$backup"
