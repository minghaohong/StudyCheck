#!/usr/bin/env bash
# v0.8.6: client AI scores are proposals; teacher confirmation is mandatory.
set -euo pipefail

old_rel=$(sudo -n readlink -f /srv/studycheck/current)
new_rel=/srv/studycheck/releases/sc-20261024-016
stage=/home/ubuntu/sc-review-quarantine-stage-20261024/receiver_server.py
backup=/srv/studycheck/backups/review_results-before-quarantine-20261024.sqlite3

[[ "$old_rel" == /srv/studycheck/releases/* ]] || exit 2
[[ ! -e "$new_rel" && ! -e "$backup" && -s "$stage" ]] || exit 2
sudo -n /usr/bin/python3 -c 'import sqlite3; src=sqlite3.connect("file:/srv/studycheck/runtime/data/review_results.sqlite3?mode=ro",uri=True); dst=sqlite3.connect("/srv/studycheck/backups/review_results-before-quarantine-20261024.sqlite3"); src.backup(dst); dst.close(); src.close()'
sudo -n mkdir -p "$new_rel"
sudo -n cp -a "$old_rel/." "$new_rel/"
sudo -n install -m 644 "$stage" "$new_rel/cloud_services/receiver/receiver_server.py"
printf '%s\n' 'sc-20261024-016 teacher-confirmation quarantine' | sudo -n tee "$new_rel/RELEASE_ID" >/dev/null
sudo -n /usr/bin/python3 -m py_compile "$new_rel/cloud_services/receiver/receiver_server.py"

rollback() {
  sudo -n ln -sfn "$old_rel" /srv/studycheck/current.rollback
  sudo -n mv -T /srv/studycheck/current.rollback /srv/studycheck/current
  sudo -n systemctl restart studycheck-receiver
}
sudo -n ln -sfn "$new_rel" /srv/studycheck/current.next
sudo -n mv -T /srv/studycheck/current.next /srv/studycheck/current
sudo -n systemctl restart studycheck-receiver
sleep 3
if ! curl -fsS http://127.0.0.1:18790/api/health | grep -q '"success": true'; then
  rollback
  exit 1
fi
code=$(curl -s -o /dev/null -w '%{http_code}' -X POST -H 'Authorization: Bearer studycheck-public-v086' -H 'Content-Type: application/json' -d '{}' http://127.0.0.1:18790/api/resubmit-request)
if [[ "$code" != "400" ]]; then
  echo "public client auth failed: $code" >&2
  rollback
  exit 1
fi
sudo -n ln -sfn "$old_rel" /srv/studycheck/previous_release.next
sudo -n mv -T /srv/studycheck/previous_release.next /srv/studycheck/previous_release
echo "DEPLOY_OK current=$(sudo -n readlink -f /srv/studycheck/current) backup=$backup public_client_status=$code"
