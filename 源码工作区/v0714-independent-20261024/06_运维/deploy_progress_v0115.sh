#!/usr/bin/env bash
set -euo pipefail
root=/srv/studycheck/current/cloud_services/homework_web
stage=/home/ubuntu/sc-progress-stage
backup=/srv/studycheck/backups/progress-stat-20261115-$(date +%H%M%S)
mkdir -p "$backup/dashboard" "$backup/templates/dashboard"
cp -p "$root/dashboard/course_lineage.py" "$backup/dashboard/"
cp -p "$root/dashboard/personal_lineage.py" "$backup/dashboard/"
cp -p "$root/dashboard/homework_baseline.py" "$backup/dashboard/"
cp -p "$root/templates/dashboard/personal_lineage.html" "$backup/templates/dashboard/"
rollback() {
  cp -p "$backup/dashboard/course_lineage.py" "$root/dashboard/course_lineage.py"
  cp -p "$backup/dashboard/personal_lineage.py" "$root/dashboard/personal_lineage.py"
  cp -p "$backup/dashboard/homework_baseline.py" "$root/dashboard/homework_baseline.py"
  cp -p "$backup/templates/dashboard/personal_lineage.html" "$root/templates/dashboard/personal_lineage.html"
  systemctl restart studycheck-web.service || true
}
trap rollback ERR
install -m 0644 "$stage/course_lineage.py" "$root/dashboard/course_lineage.py"
install -m 0644 "$stage/personal_lineage.py" "$root/dashboard/personal_lineage.py"
install -m 0644 "$stage/homework_baseline.py" "$root/dashboard/homework_baseline.py"
install -m 0644 "$stage/personal_lineage.html" "$root/templates/dashboard/personal_lineage.html"
python3 -m py_compile "$root/dashboard/course_lineage.py" "$root/dashboard/personal_lineage.py" "$root/dashboard/homework_baseline.py"
systemctl restart studycheck-web.service
sleep 2
systemctl is-active --quiet studycheck-web.service
curl -fsS --max-time 10 http://127.0.0.1:18800/health/ >/dev/null
trap - ERR
printf 'DEPLOYED backup=%s\n' "$backup"
