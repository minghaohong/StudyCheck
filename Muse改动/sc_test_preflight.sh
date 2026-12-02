#!/bin/bash
# sc_test_preflight.sh — 测试服安装前置检查（M8 第 2 段）
#
# 只读检查，不写任何文件、不启停任何服务，可随时跑（建议安装前与安装后各跑一次）。
# 用法：bash sc_test_preflight.sh [--kit-dir DIR] [--code-source DIR]
#   --kit-dir：交付件目录（默认脚本所在目录）；用于自检部署产物里是否混入生产引用。
#   --code-source：代码来源目录（默认 /srv/studycheck/current）。
# 退出码：0 全部通过；1 有检查失败（输出 FAIL 行说明原因）；2 用法错误。
set -u
KIT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
CODE_SOURCE="/srv/studycheck/current"
TEST_ROOT="/srv/studycheck/test"
WEB_PORT=18880
RECV_PORT=18791
FAIL=0

while [ $# -gt 0 ]; do
    case "$1" in
        --kit-dir) KIT_DIR="$2"; shift 2 ;;
        --code-source) CODE_SOURCE="$2"; shift 2 ;;
        -h|--help)
            echo "用法：bash $0 [--kit-dir DIR] [--code-source DIR]"
            exit 0 ;;
        *) echo "未知参数：$1" >&2; exit 2 ;;
    esac
done

ok()   { echo "PASS: $1"; }
fail() { echo "FAIL: $1"; FAIL=1; }

echo "== 测试服安装前置检查（只读） =="
echo "kit: $KIT_DIR"
echo "code source: $CODE_SOURCE"
echo "test root: $TEST_ROOT"

# 1. 磁盘：根分区可用 >= 1 GiB（测试服空库 + venv 约几百 MB，留足余量）
FREE_KB=$(df --output=avail -k / | tail -1 | tr -d ' ')
if [ "$FREE_KB" -ge 1048576 ]; then
    ok "磁盘可用 $((FREE_KB / 1024)) MiB（>= 1024 MiB）"
else
    fail "磁盘可用仅 $((FREE_KB / 1024)) MiB（< 1024 MiB），先处理磁盘再装测试服"
fi

# 2. 测试端口空闲
for PORT in $WEB_PORT $RECV_PORT; do
    if ss -tln 2>/dev/null | grep -q ":$PORT "; then
        fail "端口 $PORT 已被占用（测试服 web=18880、receiver=18791 必须空闲）"
    else
        ok "端口 $PORT 空闲"
    fi
done

# 3. 生产 7 服务仍在跑（只读检查；装测试服的前提是生产本身健康）
for SVC in studycheck-web studycheck-receiver studycheck-analytics studycheck-progress-portal studycheck-e-web studycheck-e-task-runner studycheck-collaboration-watcher; do
    if systemctl is-active --quiet "$SVC" 2>/dev/null; then
        ok "生产服务 $SVC 正在跑"
    else
        fail "生产服务 $SVC 不在跑（先确认生产状态，不要在生产异常时装测试服）"
    fi
done

# 4. 测试服路径/服务名不存在（防重复安装、防覆盖）
if [ -e "$TEST_ROOT" ]; then
    fail "测试服目录已存在：$TEST_ROOT（先手工确认里面是什么，不要直接覆盖）"
else
    ok "测试服目录不存在（可新建）"
fi
for UNIT in sc-test-web.service sc-test-receiver.service; do
    if [ -e "/etc/systemd/system/$UNIT" ]; then
        fail "单元已存在：/etc/systemd/system/$UNIT（先确认，不要覆盖）"
    else
        ok "单元不存在：$UNIT（可安装）"
    fi
done

# 5. 代码来源存在且是代码树（不是生产数据目录）
#    注意：生产代码树是 root 专属权限，非 root 跑前置检查时读不到——此时只报
#    SKIP（安装脚本以 root 跑时会重查这一项），不算失败。
#    test -e 在父目录无权访问时也会返回假，分不清“不存在”与“无权看”，
#    所以先用 sudo -n 确认存在性，再下结论。
if [ -f "$CODE_SOURCE/cloud_services/homework_web/manage.py" ] && [ -f "$CODE_SOURCE/cloud_services/receiver/receiver_server.py" ]; then
    ok "代码来源是有效代码树：$CODE_SOURCE"
elif sudo -n test -e "$CODE_SOURCE" 2>/dev/null; then
    echo "SKIP: 代码来源存在但当前用户无权读取（$CODE_SOURCE，安装时以 root 身份重查）"
elif [ -e "$CODE_SOURCE" ]; then
    fail "代码来源缺少 manage.py 或 receiver_server.py：$CODE_SOURCE"
else
    PARENT="$(dirname "$CODE_SOURCE")"
    if [ -d "$PARENT" ] && [ -r "$PARENT" ] && [ -x "$PARENT" ]; then
        fail "代码来源不存在：$CODE_SOURCE"
    else
        echo "SKIP: 代码来源无法确认（父目录无权访问，安装时以 root 身份重查）"
    fi
fi

# 6. 路径不重叠：测试服根目录不得是任何生产路径的前缀、也不得被生产路径包含
for PROD in /srv/studycheck/current /srv/studycheck/runtime /srv/studycheck/secrets /srv/studycheck/backups; do
    case "$TEST_ROOT" in
        "$PROD"/*|"$PROD") fail "测试服根目录与生产路径重叠：$TEST_ROOT vs $PROD" ;;
        *) : ;;
    esac
    case "$PROD" in
        "$TEST_ROOT"/*) fail "生产路径落在测试服根目录下：$PROD vs $TEST_ROOT" ;;
        *) : ;;
    esac
done
ok "测试服根目录与生产路径无重叠"

# 7. 部署产物自检：单元/模板/片段里不得出现生产端口、生产路径、生产服务名
#    （安装脚本本身可以提生产路径——它是检查与复制的依据，不计入本项。）
ARTIFACTS="sc_test_web.service sc_test_receiver.service sc_test.env.example sc_test_receiver.json.example sc_test_caddy_snippet"
forbidden="127.0.0.1:18800 127.0.0.1:18790 /srv/studycheck/current /srv/studycheck/runtime/data /srv/studycheck/secrets/staging.env studycheck-web studycheck-receiver"
FOUND=""
for f in $ARTIFACTS; do
    [ -f "$KIT_DIR/$f" ] || { fail "交付件缺失：$KIT_DIR/$f"; continue; }
    for pat in $forbidden; do
        if grep -F -q "$pat" "$KIT_DIR/$f" 2>/dev/null; then
            FOUND="$FOUND $f:$pat"
        fi
    done
done
if [ -n "$FOUND" ]; then
    fail "部署产物混入生产引用：$FOUND"
else
    ok "部署产物无生产端口/路径/服务名引用"
fi

echo "== 前置检查结果：$([ "$FAIL" -eq 0 ] && echo 全部通过 || echo 有失败项) =="
exit "$FAIL"
