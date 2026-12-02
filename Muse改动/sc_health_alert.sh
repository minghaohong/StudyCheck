#!/bin/bash
# StudyCheck /health告警检查脚本（M8第1段：每日备份＋/health告警）
# ============================================================================
# 目标安装位置：/opt/heimei-backup/sc_health_alert.sh（与和美监控脚本同目录）
# 建议运行：systemd timer每5分钟，或cron每5分钟（见配套sc_health_alert.timer，待上线，未安装）
# 只读检查，不重启服务、不改生产文件。
#
# 检查三项（任一不通即记日志，退出码1）：
# 1. 正式服/health：http://127.0.0.1:18800/health/ 期望HTTP 200且体含 "ok": true
# （注：/health不带斜杠会301跳到/health/，故直接查带斜杠的地址；
# /api/health在18800上是404，不是健康检查口径）
# 2. 接收端/api/health：http://127.0.0.1:18790/api/health 期望HTTP 200
# 3. 更新清单：https://xn--0trse316ksta.top/updates/update_manifest.json（和美绣品.top）期望HTTP 200
#
# 告警通道（2026-11-26实查结论）：
# 现有配置/srv/studycheck/runtime/config/reporter-dry-run.json里有wecom_webhook_url键，
# 但值为空，未配置真实地址；其余命中"webhook"字样的只是reporter示例配置与dry-run代码，
# 没有可用的已配webhook。因此：告警通道待定，需铭浩提供webhook。
# 本脚本只记日志，不对外发。Webhook接入方式已预留：
# 上线时由铭浩把企业微信webhook地址写进服务器端文件/etc/sc-health-alert.env
# （一行WECOM_WEBHOOK_URL=<地址>，0600 root可读，不进任何仓库与聊天记录），
# 脚本检测到非空地址后才会在“新故障/每小时复报”时POST一条文本告警，
# 地址本身永不打印到日志或终端。
# 状态文件/var/lib/sc-health-alert.state用于“只在新故障时报一次、故障持续每小时复报一次”，
# 避免每5分钟刷屏。
#
# 环境变量覆盖（仅供试跑）：SC_HEALTH_LOG、SC_HEALTH_STATE、SC_HEALTH_ENV
# 退出码：0三项全通；1任一不通。

LOG_FILE="${SC_HEALTH_LOG:-/var/log/sc-health-alert.log}"
STATE_FILE="${SC_HEALTH_STATE:-/var/lib/sc-health-alert.state}"
ENV_FILE="${SC_HEALTH_ENV:-/etc/sc-health-alert.env}"
ALERT_INTERVAL=3600

WEB_HEALTH="http://127.0.0.1:18800/health/"
RECEIVER_HEALTH="http://127.0.0.1:18790/api/health"
MANIFEST_URL="https://xn--0trse316ksta.top/updates/update_manifest.json"

now() { date '+%F %T';}

log() { echo "$(now) $*" | tee -a "$LOG_FILE";}

declare -A LAST_STATUS
declare -A LAST_ALERT

if test -f "$STATE_FILE"; then
while IFS='=' read -r k v; do
case "$k" in
status_*) LAST_STATUS["${k#status_}"]="$v";;
alert_*) LAST_ALERT["${k#alert_}"]="$v";;
esac
done < "$STATE_FILE"
fi

save_state() {
{
for k in "${!LAST_STATUS[@]}"; do echo "status_$k=${LAST_STATUS[$k]}"; done
for k in "${!LAST_ALERT[@]}"; do echo "alert_$k=${LAST_ALERT[$k]}"; done
} > "$STATE_FILE.tmp" && mv "$STATE_FILE.tmp" "$STATE_FILE"
}

WEBHOOK_URL=""
if test -f "$ENV_FILE"; then
set -a
# shellcheck disable=SC1090
. "$ENV_FILE" 2>/dev/null
set +a
WEBHOOK_URL="${WECOM_WEBHOOK_URL:-}"
fi

if test -n "$WEBHOOK_URL"; then
CHANNEL="wecom-webhook(已配置)"
else
CHANNEL="待定（需铭浩提供webhook，当前只记日志）"
fi

post_wecom() {
local text="$1"
local payload
payload=$(python3 -c 'import json,sys; print(json.dumps({"msgtype":"text","text":{"content":sys.argv[1]}}, ensure_ascii=False))' "$text")
curl -s -m 10 -o /dev/null -H 'Content-Type: application/json' -d "$payload" "$WEBHOOK_URL" 2>/dev/null
}

send_alert() {
local item="$1"
local detail="$2"
local ts
ts=$(date +%s)
local last="${LAST_ALERT[$item]:-0}"
local prev="${LAST_STATUS[$item]:-OK}"
local should_send=0
case "$prev" in
FAIL) (( ts - last >= ALERT_INTERVAL)) && should_send=1;;
*) should_send=1;;
esac
case "$should_send" in
1)
if test -n "$WEBHOOK_URL"; then
post_wecom "$item异常：$detail（$(now)）"
log "ALERT 已发企业微信：$item：$detail"
else
log "ALERT（通道待定，需铭浩提供webhook，未对外发）：$item：$detail"
fi
LAST_ALERT["$item"]="$ts"
;;
*)
log "ALERT 跳过复报（1小时内已报过）：$item"
;;
esac
}

check_http() {
local item="$1"
local url="$2"
local expect="$3"
local body code ok=0
body=$(curl -s -m 10 -w '\n%{http_code}' "$url" 2>/dev/null)
code=$(echo "$body" | tail -n 1)
body=$(echo "$body" | head -n -1)
case "$code" in
200)
if test -z "$expect"; then
ok=1
elif echo "$body" | grep -q "$expect"; then
ok=1
fi
;;
esac
case "$ok" in
1)
log "OK $item HTTP $code $url"
case "${LAST_STATUS[$item]:-OK}" in
FAIL)
log "RECOVERED $item已恢复"
if test -n "$WEBHOOK_URL"; then
post_wecom "$item已恢复（$(now)）"
fi
;;
esac
LAST_STATUS["$item"]="OK"
return 0
;;
*)
log "FAIL $item HTTP ${code:-000} $url"
send_alert "$item" "HTTP ${code:-000}（期望200）"
LAST_STATUS["$item"]="FAIL"
return 1
;;
esac
}

log "--- 健康检查开始（告警通道：$CHANNEL）---"
RC=0
check_http "web-health" "$WEB_HEALTH" '"ok": true' || RC=1
check_http "receiver-health" "$RECEIVER_HEALTH" "" || RC=1
check_http "update-manifest" "$MANIFEST_URL" "" || RC=1
save_state
case "$RC" in
0) log "--- 健康检查全部通过 ---";;
*) log "--- 健康检查有失败项，见上 ---";;
esac
exit "$RC"
