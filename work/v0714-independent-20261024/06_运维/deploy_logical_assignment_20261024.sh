#!/usr/bin/env bash
# v0.8.7 backend: teacher home + analytics drop a homework title only once.
set -euo pipefail

new_rel=/srv/studycheck/releases/sc-20261024-022
stage=/home/ubuntu/sc-logical-stage-20261024
old_rel=$(sudo -n readlink -f /srv/studycheck/current)

[[ "$old_rel" == /srv/studycheck/releases/* ]] || exit 2
[[ ! -e "$new_rel" ]] || exit 2
[[ -f "$stage/views.py" && -f "$stage/analytics.py" && -f "$stage/logical_assignment.py" ]] || exit 2

sudo -n mkdir -p "$new_rel"
sudo -n cp -a "$old_rel/." "$new_rel/"
sudo -n install -m 644 "$stage/views.py" "$new_rel/cloud_services/homework_web/dashboard/views.py"
sudo -n install -m 644 "$stage/analytics.py" "$new_rel/cloud_services/homework_web/dashboard/analytics.py"
sudo -n install -m 644 "$stage/logical_assignment.py" "$new_rel/cloud_services/homework_web/dashboard/logical_assignment.py"
printf '%s\n' 'sc-20261024-022 logical-assignment-options' | sudo -n tee "$new_rel/RELEASE_ID" >/dev/null

sudo -n /usr/bin/python3 -m py_compile \
  "$new_rel/cloud_services/homework_web/dashboard/views.py" \
  "$new_rel/cloud_services/homework_web/dashboard/analytics.py" \
  "$new_rel/cloud_services/homework_web/dashboard/logical_assignment.py"

rollback() {
  sudo -n ln -sfn "$old_rel" /srv/studycheck/current.rollback
  sudo -n mv -T /srv/studycheck/current.rollback /srv/studycheck/current
  sudo -n systemctl restart studycheck-web
}
trap rollback ERR

sudo -n ln -sfn "$new_rel" /srv/studycheck/current.next
sudo -n mv -T /srv/studycheck/current.next /srv/studycheck/current
sudo -n systemctl restart studycheck-web
sleep 4

curl -fsS http://127.0.0.1:18800/health/ | grep -q '"degraded": false' || { echo "health degraded" >&2; rollback; exit 1; }
code=$(curl -s -o /dev/null -w '%{http_code}' http://127.0.0.1:18800/teacher/)
[[ "$code" == "200" || "$code" == "302" ]] || { echo "teacher home HTTP $code" >&2; rollback; exit 1; }

trap - ERR
sudo -n ln -sfn "$old_rel" /srv/studycheck/previous_release.next
sudo -n mv -T /srv/studycheck/previous_release.next /srv/studycheck/previous_release
echo "DEPLOY_OK current=$new_rel previous=$old_rel"
