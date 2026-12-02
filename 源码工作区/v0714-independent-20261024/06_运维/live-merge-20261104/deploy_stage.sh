#!/usr/bin/env bash
set -euo pipefail

base=/srv/studycheck
expected_old="$base/releases/sc-20261101-064-personal-lineage"
new="$base/releases/sc-20261104-065-v0916-align"
old="$(readlink -f "$base/current")"
if [[ "$old" != "$expected_old" ]]; then
  echo "current changed; refusing deployment: $old" >&2
  exit 2
fi
test -f "$new/cloud_services/homework_web/templates/dashboard/card_progress.html"
test -f "$new/cloud_services/receiver/student_profile_store.py"

backup="$base/runtime/backups/review_results-before-v0916-$(date +%Y%m%d-%H%M%S).sqlite3"
python3 - "$base/runtime/data/review_results.sqlite3" "$backup" <<'PY'
import sqlite3, sys
source = sqlite3.connect(f'file:{sys.argv[1]}?mode=ro', uri=True)
target = sqlite3.connect(sys.argv[2])
source.backup(target)
target.close()
source.close()
PY
chmod 600 "$backup"
echo "database backup: $backup"

rollback() {
  echo "deployment failed; restoring previous release" >&2
  ln -sfn "$old" "$base/current.new"
  mv -Tf "$base/current.new" "$base/current"
  systemctl restart studycheck-receiver studycheck-web || true
}
trap rollback ERR

ln -sfn "$old" "$base/previous_release.new"
mv -Tf "$base/previous_release.new" "$base/previous_release"
ln -sfn "$new" "$base/current.new"
mv -Tf "$base/current.new" "$base/current"
systemctl restart studycheck-receiver studycheck-web
systemctl is-active --quiet studycheck-receiver
systemctl is-active --quiet studycheck-web
curl --retry 12 --retry-connrefused --retry-delay 2 --fail --silent --show-error --max-time 15 http://127.0.0.1:18800/health/ > /dev/null
curl --retry 12 --retry-connrefused --retry-delay 2 --fail --silent --show-error --max-time 15 http://127.0.0.1:18790/api/health > /dev/null
trap - ERR
echo "deployed: $(readlink -f "$base/current")"
