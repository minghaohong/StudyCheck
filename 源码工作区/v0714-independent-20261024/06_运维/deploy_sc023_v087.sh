#!/usr/bin/env bash
# 上线 v0.8.7 后端补丁：只替换 receiver/student_flow.py
#   背景：20 分钟只应限制作答保存，不应限制提交。线上 022 里 ANSWER_WINDOW_EXPIRED
#         仍然是 block 级，会把「先看完的视频超时」变成「整份作业交不上去」。
#   做法：新建 release 023（从 current 整份复制），只覆盖这一个文件 → 切 current →
#         重启 → 探活；任一探活失败自动回滚到 022。
set -euo pipefail

new_rel=/srv/studycheck/releases/sc-20261025-023
stage=/home/ubuntu/sc-stage-v087/student_flow.py
old_rel=$(sudo -n readlink -f /srv/studycheck/current)

if [[ -e "$new_rel" ]]; then
  echo "RELEASE_EXISTS: $new_rel" >&2
  exit 2
fi
[[ -f "$stage" ]] || { echo "MISSING_STAGE_FILE: $stage" >&2; exit 2; }

echo "OLD_RELEASE=$old_rel"
sudo -n mkdir -p "$new_rel"
sudo -n cp -a "$old_rel/." "$new_rel/"
sudo -n cp -a "$stage" "$new_rel/cloud_services/receiver/student_flow.py"
sudo -n chmod 644 "$new_rel/cloud_services/receiver/student_flow.py"
printf '%s\n' 'sc-20261025-023 v0.8.7 窗口只限保存不限提交' | sudo -n tee "$new_rel/RELEASE_ID" >/dev/null

echo "=== 新 release 校验 ==="
sudo -n /srv/studycheck/runtime/venv/bin/python -c "import py_compile,sys; py_compile.compile('$new_rel/cloud_services/receiver/student_flow.py', doraise=True); print('COMPILE_OK')"
sudo -n grep -c "level=WARN" "$new_rel/cloud_services/receiver/student_flow.py" || true

rollback() {
  echo "ROLLBACK_BEGIN" >&2
  sudo -n ln -sfn "$old_rel" /srv/studycheck/current.new
  sudo -n mv -T /srv/studycheck/current.new /srv/studycheck/current
  sudo -n systemctl restart studycheck-web studycheck-receiver
  sleep 3
  echo "ROLLBACK_DONE -> $(sudo -n readlink -f /srv/studycheck/current)" >&2
}

sudo -n ln -sfn "$new_rel" /srv/studycheck/current.new
sudo -n mv -T /srv/studycheck/current.new /srv/studycheck/current
sudo -n ln -sfn "$old_rel" /srv/studycheck/previous_release.new
sudo -n mv -T /srv/studycheck/previous_release.new /srv/studycheck/previous_release
sudo -n systemctl restart studycheck-web studycheck-receiver
sleep 4

if ! curl -fsS http://127.0.0.1:18800/health/ | grep -q '"degraded": false'; then
  echo "WEB_HEALTH_FAILED" >&2
  rollback
  exit 1
fi
echo "WEB_HEALTH_OK"

receiver_code=$(curl -s -o /dev/null -w '%{http_code}' http://127.0.0.1:18790/api/status || true)
echo "RECEIVER_STATUS_CODE=$receiver_code"
if [[ "$receiver_code" == "000" || "$receiver_code" -ge 500 ]]; then
  echo "RECEIVER_UNHEALTHY" >&2
  rollback
  exit 1
fi

echo "DEPLOY_OK"
sudo -n readlink -f /srv/studycheck/current
