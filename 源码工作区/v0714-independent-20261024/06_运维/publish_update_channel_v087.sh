#!/usr/bin/env bash
# 把 v0.8.7 发布到腾讯云在线更新备用源（/opt/studycheck-updates）。
#
# 背景：客户端默认从 https://xn--0trse316ksta.top/updates/update_manifest.json 取清单，
# 主源是 GitHub Releases，腾讯云是备用源（校园网到不了 GitHub 时回落）。
# 两个源必须逐字节一致，否则学生装到的是另一个包。
#
# 前置：产物已 scp 到 ~/sc-stage-v087/
#   StudyCheckSetup-v0.8.7.exe
#   StudyCheck-v0.8.7-portable.zip
#   update_manifest.json
#
# 用法（在服务器上）：sudo bash publish_update_channel_v087.sh
# 退出码：0=成功；非 0=失败（旧清单已备份，原文件不被破坏）

set -euo pipefail

VER="0.8.7"
STAGE="/home/ubuntu/sc-stage-v087"
DIR="/opt/studycheck-updates"
EXE="StudyCheckSetup-v${VER}.exe"
ZIP="StudyCheck-v${VER}-portable.zip"
MAN="update_manifest.json"
TS="$(date +%Y%m%d-%H%M%S)"

log() { printf '[%s] %s\n' "$(date '+%F %T')" "$*"; }

for f in "${STAGE}/${EXE}" "${STAGE}/${ZIP}" "${STAGE}/${MAN}"; do
  [[ -f "$f" ]] || { log "缺少文件：$f"; exit 1; }
done

# 清单自检：版本、文件名、哈希必须与产物一致，否则宁可不发
EXPECT_VER="$(python3 -c 'import json,sys;print(json.load(open(sys.argv[1]))["version"])' "${STAGE}/${MAN}")"
EXPECT_EXE_SHA="$(python3 -c 'import json,sys;print(json.load(open(sys.argv[1]))["sha256"])' "${STAGE}/${MAN}")"
EXPECT_ZIP_SHA="$(python3 -c 'import json,sys;print(json.load(open(sys.argv[1]))["portable_sha256"])' "${STAGE}/${MAN}")"
REAL_EXE_SHA="$(sha256sum "${STAGE}/${EXE}" | awk '{print $1}')"
REAL_ZIP_SHA="$(sha256sum "${STAGE}/${ZIP}" | awk '{print $1}')"

[[ "$EXPECT_VER" == "$VER" ]] || { log "清单版本 ${EXPECT_VER} != ${VER}，中止"; exit 1; }
[[ "$EXPECT_EXE_SHA" == "$REAL_EXE_SHA" ]] || { log "安装包哈希不符：清单 ${EXPECT_EXE_SHA:0:12}… 实际 ${REAL_EXE_SHA:0:12}…"; exit 1; }
[[ "$EXPECT_ZIP_SHA" == "$REAL_ZIP_SHA" ]] || { log "便携包哈希不符：清单 ${EXPECT_ZIP_SHA:0:12}… 实际 ${REAL_ZIP_SHA:0:12}…"; exit 1; }
log "清单自检通过：version=${VER} exe=${REAL_EXE_SHA:0:12}… zip=${REAL_ZIP_SHA:0:12}…"

# 备份现有清单，再原子替换产物（先写 .new 再 mv，避免下载到半个文件）
cp -p "${DIR}/${MAN}" "${DIR}/${MAN}.bak-v087-${TS}"
for pair in "${EXE}:${REAL_EXE_SHA}" "${ZIP}:${REAL_ZIP_SHA}"; do
  name="${pair%%:*}"
  cp "${STAGE}/${name}" "${DIR}/${name}.new"
  chown root:root "${DIR}/${name}.new"
  chmod 644 "${DIR}/${name}.new"
  mv -T "${DIR}/${name}.new" "${DIR}/${name}"
  log "已发布 ${name}"
done
install -o root -g root -m 644 "${STAGE}/${MAN}" "${DIR}/${MAN}.new"
mv -T "${DIR}/${MAN}.new" "${DIR}/${MAN}"
log "已发布 ${MAN}"

# 保留策略：只留最近两个版本（0.8.7 + 0.8.6）
for old in \
  "StudyCheckSetup-v0.7.12.exe" "StudyCheck-v0.7.12-portable.zip" \
  "StudyCheckSetup-v0.7.13.exe" "StudyCheck-v0.7.13-portable.zip" \
  "StudyCheckSetup-v0.8.1.exe"  "StudyCheck-v0.8.1-portable.zip"; do
  if [[ -e "${DIR}/${old}" ]]; then rm -f "${DIR}/${old}"; log "已清理旧版本 ${old}"; fi
done

log "---- 通道现状 ----"
ls -l "${DIR}" | grep -E "StudyCheckSetup-v0\.8\.|StudyCheck-v0\.8\..*portable|update_manifest.json$"
sha256sum "${DIR}/${EXE}" "${DIR}/${ZIP}"
log "PUBLISH_OK v${VER}"
