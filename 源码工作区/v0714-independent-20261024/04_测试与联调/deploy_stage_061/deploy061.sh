#!/usr/bin/env bash
set -Eeuo pipefail

base=/srv/studycheck
release_id=sc-20261030-061-wizard-plan
previous=$(readlink -f "$base/current")
target="$base/releases/$release_id"
expected="$base/releases/sc-20261030-060-evidence"
[[ "$previous" == "$expected" ]] || { echo "Unexpected active release: $previous" >&2; exit 1; }
[[ ! -e "$target" ]] || { echo "Target release already exists: $target" >&2; exit 1; }
[[ -f /tmp/studycheck-061-patch.tgz ]] || exit 1

db="$base/runtime/data/review_results.sqlite3"
backup="$base/backups/review_results.20261030.pre061.sqlite3"
[[ ! -e "$backup" ]] || { echo "Backup already exists: $backup" >&2; exit 1; }
python3 - "$db" "$backup" <<'PY'
import sqlite3, sys
source = sqlite3.connect(sys.argv[1])
dest = sqlite3.connect(sys.argv[2])
try:
    source.backup(dest)
finally:
    dest.close()
    source.close()
PY

cp -a "$previous" "$target"
tar -xzf /tmp/studycheck-061-patch.tgz -C "$target"
chown -R studycheck-deploy:studycheck-deploy "$target"
printf '%s\n' "$release_id" > "$target/RELEASE_ID"
for path in dashboard/views.py dashboard/views_schedule.py; do
    runuser -u studycheck-deploy -- "$base/runtime/venv/bin/python" -m py_compile \
        "$target/cloud_services/homework_web/$path"
done
(
    cd "$target/cloud_services/homework_web"
    set -a
    . "$base/secrets/staging.env"
    set +a
    runuser -u studycheck-deploy -- "$base/runtime/venv/bin/python" manage.py check --deploy >/tmp/studycheck-061-check.log 2>&1 || {
        cat /tmp/studycheck-061-check.log >&2
        exit 1
    }
)

rollback() {
    if [[ ${activated:-0} == 1 ]]; then
        ln -sfn "$previous" "$base/current.rollback"
        mv -Tf "$base/current.rollback" "$base/current"
        sed -i "s/^STUDYCHECK_RELEASE_ID=.*/STUDYCHECK_RELEASE_ID=$(basename "$previous")/" "$base/secrets/staging.env"
        printf '%s\n' "$(basename "$previous")" > "$base/state/current_release"
        systemctl restart studycheck-web studycheck-receiver
    fi
}
activated=0
trap rollback ERR
ln -sfn "$target" "$base/current.next"
mv -Tf "$base/current.next" "$base/current"
activated=1
ln -sfn "$previous" "$base/previous_release.next"
mv -Tf "$base/previous_release.next" "$base/previous_release"
sed -i "s/^STUDYCHECK_RELEASE_ID=.*/STUDYCHECK_RELEASE_ID=$release_id/" "$base/secrets/staging.env"
printf '%s\n' "$release_id" > "$base/state/current_release"
systemctl restart studycheck-web studycheck-receiver
for _ in $(seq 1 30); do
    if curl -fsS --max-time 3 http://127.0.0.1:18800/health/ | grep -q '"degraded": false'; then
        echo "$release_id ACTIVE; backup=$backup"
        trap - ERR
        exit 0
    fi
    sleep 1
done
echo "Health check failed" >&2
false
