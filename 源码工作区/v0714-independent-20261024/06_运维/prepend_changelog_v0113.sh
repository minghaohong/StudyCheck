#!/usr/bin/env bash
set -euo pipefail
entry=/home/ubuntu/sc-changelog-entry-v0113.md
log=/srv/studycheck/CHANGELOG.md
next=/srv/studycheck/CHANGELOG.md.new
test -s "$entry"
test -s "$log"
if head -n 1 "$log" | grep -q '发布 StudyCheck v0.11.3 双通道在线更新'; then
  exit 0
fi
cat "$entry" "$log" > "$next"
chown --reference="$log" "$next"
chmod --reference="$log" "$next"
mv "$next" "$log"
head -n 2 "$log"
