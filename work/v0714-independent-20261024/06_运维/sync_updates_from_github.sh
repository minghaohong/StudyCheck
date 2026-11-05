#!/usr/bin/env bash
# StudyCheck 在线更新：从 GitHub Release 同步安装包到腾讯云备用源。
#
# 背景：主源是 GitHub Releases，但部分校园网/代理到不了 github.com
# （实测：CONNECT tunnel 502、直连 connection reset）。腾讯云源可达，
# 所以备用源必须「内容和 GitHub 逐字节一致」，否则学生回落下来装的是另一个包。
# 本脚本保证这一点：从 GitHub 拉取 → 校验 SHA-256 → 原子替换，校验不过绝不落地。
#
# 用法（在服务器上）：
#   sudo bash /opt/studycheck-updates/sync_updates_from_github.sh <版本号>    # 例如 v0.8.6
#   不带参数时读取 /opt/studycheck-updates/update_manifest.json 里的 version
#
# 退出码：0=成功或已是最新；1=失败（原文件不会被破坏）

set -euo pipefail

UPDATES_DIR="/opt/studycheck-updates"
MANIFEST="${UPDATES_DIR}/update_manifest.json"

if [[ $# -ge 1 ]]; then
  VERSION_INPUT="$1"
else
  VERSION_INPUT="$(python3 -c 'import json;print(json.load(open("'"$MANIFEST"'"))["version"])')"
fi
VERSION="${VERSION_INPUT#v}"
TAG="v${VERSION}"

REPO_URL="https://github.com/minghaohong/StudyCheck/releases/download/${TAG}"
EXE_NAME="StudyCheckSetup-v${VERSION}.exe"
ZIP_NAME="StudyCheck-v${VERSION}-portable.zip"

EXPECTED_EXE_SHA="$(python3 -c 'import json;print(json.load(open("'"$MANIFEST"'"))["sha256"])')"
EXPECTED_ZIP_SHA="$(python3 -c 'import json;print(json.load(open("'"$MANIFEST"'"))["portable_sha256"])')"

log() { printf '[%s] %s\n' "$(date '+%F %T')" "$*"; }

sync_one() {
  local name="$1" expected="$2"
  local target="${UPDATES_DIR}/${name}"
  local tmp="${target}.sync"

  if [[ -f "$target" ]] && [[ "$(sha256sum "$target" | awk '{print $1}')" == "$expected" ]]; then
    log "已是最新，跳过：${name}"
    return 0
  fi

  log "从 GitHub 拉取：${REPO_URL}/${name}"
  curl -fsSL --retry 2 --retry-delay 3 --connect-timeout 15 --max-time 900 \
    -o "$tmp" "${REPO_URL}/${name}"

  local actual
  actual="$(sha256sum "$tmp" | awk '{print $1}')"
  if [[ "$actual" != "$expected" ]]; then
    rm -f "$tmp"
    log "校验失败，已丢弃：${name}（期望 ${expected:0:12}… 实际 ${actual:0:12}…）"
    return 1
  fi

  chmod 644 "$tmp"
  mv -T "$tmp" "$target"
  log "同步完成：${name}（sha256 ${actual:0:12}…）"
}

log "开始同步 ${TAG} → ${UPDATES_DIR}"
sync_one "$EXE_NAME" "$EXPECTED_EXE_SHA"
sync_one "$ZIP_NAME" "$EXPECTED_ZIP_SHA"
log "全部完成：备用源已与 GitHub Release ${TAG} 逐字节一致"
