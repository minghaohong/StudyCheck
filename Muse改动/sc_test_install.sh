#!/bin/bash
# sc_test_install.sh — 测试服安装脚本（M8 第 2 段）
#
# 用法（服务器上，root）：
#   bash sc_test_install.sh [--kit-dir DIR] [--code-source DIR] [--start]
#   --kit-dir：交付件目录（默认脚本所在目录，需含 sc_test_preflight.sh、
#     sc_test_verify.sh、两个 .service、两个模板、caddy 片段）
#   --code-source：代码来源目录（默认 /srv/studycheck/current，即生产代码树；
#     干净服务器上先 git clone 仓库，再用 --code-source <检出目录>）
#   --start：装完后直接 enable + start 两个测试服务（默认不加 = 只装不启动，
#     上线冻结期间不要加）
#
# 安全保证：
# - 先跑 sc_test_preflight.sh，任一检查失败立即退出，什么都不写；
# - 只写 /srv/studycheck/test、/etc/systemd/system/sc-test-*；
#   绝不写生产路径、绝不启停/重载生产服务、绝不动生产数据库；
# - 代码只从代码树复制，复制后删掉一切 *.sqlite3 / *.db / *.env / __pycache__，
#   再断言复查：残留一个即中止并删除刚建的测试树；
# - 令牌与密钥全部现生成，绝不读取生产 staging.env / receiver.json。
set -euo pipefail
KIT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
CODE_SOURCE="/srv/studycheck/current"
TEST_ROOT="/srv/studycheck/test"
START=0

while [ $# -gt 0 ]; do
    case "$1" in
        --kit-dir) KIT_DIR="$2"; shift 2 ;;
        --code-source) CODE_SOURCE="$2"; shift 2 ;;
        --start) START=1; shift ;;
        -h|--help)
            echo "用法：bash $0 [--kit-dir DIR] [--code-source DIR] [--start]"
            exit 0 ;;
        *) echo "未知参数：$1" >&2; exit 2 ;;
    esac
done

step() { echo; echo "== $1 =="; }
fail() { echo "安装中止：$1" >&2; exit 1; }

[ "$(id -u)" -eq 0 ] || fail "必须用 root 跑（要写 /srv/studycheck/test 与 /etc/systemd/system）"

# 0. 前置检查（只读；失败即停，什么都不写）
step "0/8 前置检查"
bash "$KIT_DIR/sc_test_preflight.sh" --kit-dir "$KIT_DIR" --code-source "$CODE_SOURCE" \
    || fail "前置检查未通过，见上方 FAIL 行"

CODE_REAL="$(readlink -f "$CODE_SOURCE")"
[ -f "$CODE_REAL/cloud_services/homework_web/manage.py" ] \
    || fail "代码来源无效：$CODE_REAL"

# 1. 建目录
step "1/8 建测试服目录"
mkdir -p "$TEST_ROOT/current/cloud_services" \
         "$TEST_ROOT/runtime/config" "$TEST_ROOT/runtime/data" "$TEST_ROOT/runtime/logs" \
         "$TEST_ROOT/secrets"
chmod 755 "$TEST_ROOT" "$TEST_ROOT/current" "$TEST_ROOT/runtime"
chmod 700 "$TEST_ROOT/secrets"

# 2. 复制代码（只复制代码；数据库/环境文件/缓存一律不带）
step "2/8 复制代码（生产代码树 -> 测试服代码树）"
cp -a "$CODE_REAL/cloud_services/homework_web" "$TEST_ROOT/current/cloud_services/homework_web"
cp -a "$CODE_REAL/cloud_services/receiver"    "$TEST_ROOT/current/cloud_services/receiver"
find "$TEST_ROOT/current" \( -name '__pycache__' -type d -o -name '*.pyc' \
    -o -name '*.sqlite3' -o -name '*.db' -o -name '*.env' -o -name '.env' \) \
    -exec rm -rf {} + 2>/dev/null || true
LEAKS=$(find "$TEST_ROOT/current" \( -name '*.sqlite3' -o -name '*.db' -o -name '*.env' \) -print 2>/dev/null | head -5)
if [ -n "$LEAKS" ]; then
    echo "复制后仍残留数据库/环境文件，删除测试树并中止：$LEAKS" >&2
    rm -rf "$TEST_ROOT"
    exit 1
fi
echo "代码已复制（无数据库/环境文件残留）"

# 3. 建测试 venv 并装依赖
step "3/8 建测试 venv 并装依赖"
python3 -m venv "$TEST_ROOT/venv" || fail "建 venv 失败"
"$TEST_ROOT/venv/bin/pip" install --quiet --upgrade pip \
    || fail "升级 pip 失败（检查服务器联网）"
"$TEST_ROOT/venv/bin/pip" install --quiet \
    -r "$TEST_ROOT/current/cloud_services/homework_web/requirements.txt" \
    || fail "装依赖失败（检查服务器联网与 requirements.txt）"
"$TEST_ROOT/venv/bin/python" -c "import django, gunicorn; print('Django', django.get_version())"

# 4. 生成测试服密钥与令牌（现生成，0600，绝不读生产值）
step "4/8 生成测试服密钥与令牌"
umask 077
SECRET_KEY=$(python3 -c "import secrets; print(secrets.token_urlsafe(48))")
VERIFY_SECRET=$(python3 -c "import secrets; print(secrets.token_hex(32))")
API_TOKEN=$(python3 -c "import secrets; print(secrets.token_hex(32))")
ADMIN_TOKEN=$(python3 -c "import secrets; print(secrets.token_hex(32))")
cat > "$TEST_ROOT/secrets/test.env" <<EOF
DJANGO_DEBUG=false
DJANGO_SECRET_KEY=$SECRET_KEY
DJANGO_ALLOWED_HOSTS=127.0.0.1,localhost
DJANGO_DATABASE_PATH=$TEST_ROOT/runtime/data/accounts.sqlite3
REVIEW_DATABASE_PATH=$TEST_ROOT/runtime/data/review_results.sqlite3
DJANGO_STATIC_ROOT=$TEST_ROOT/runtime/staticfiles
DEVICE_TOKEN_VERIFY_SECRET=$VERIFY_SECRET
EOF
chmod 600 "$TEST_ROOT/secrets/test.env"
cat > "$TEST_ROOT/runtime/config/receiver.json" <<EOF
{
  "host": "127.0.0.1",
  "port": 18791,
  "database_path": "$TEST_ROOT/runtime/data/review_results.sqlite3",
  "teacher_feedback_db_path": "$TEST_ROOT/runtime/data/accounts.sqlite3",
  "api_token": "$API_TOKEN",
  "admin_token": "$ADMIN_TOKEN",
  "auto_close_after_final": true,
  "auto_close_time": "10:00",
  "auto_close_check_interval_seconds": 300,
  "device_token_verify_url": "http://127.0.0.1:18880/api/auth/device-tokens/verify/",
  "legacy_token_read_only": false
}
EOF
chmod 600 "$TEST_ROOT/runtime/config/receiver.json"
echo "test.env 与 receiver.json 已生成（0600 root；令牌只显示一次，请妥善记录）"
echo "测试服 api_token（只显示这一次）: $API_TOKEN"
echo "测试服 admin_token（只显示这一次）: $ADMIN_TOKEN"

# 5. 建测试库（全新空库；migrate + collectstatic）
step "5/8 建测试库（migrate + collectstatic）"
FREE_KB=$(df --output=avail -k / | tail -1 | tr -d ' ')
[ "$FREE_KB" -ge 1048576 ] || fail "磁盘可用不足 1 GiB，中止"
set -a
# shellcheck disable=SC1091
. "$TEST_ROOT/secrets/test.env"
set +a
cd "$TEST_ROOT/current/cloud_services/homework_web"
"$TEST_ROOT/venv/bin/python" manage.py migrate --noinput \
    || fail "migrate 失败"
"$TEST_ROOT/venv/bin/python" manage.py collectstatic --noinput --clear \
    || fail "collectstatic 失败"
"$TEST_ROOT/venv/bin/python" manage.py check \
    || fail "Django check 失败"
ls -la "$TEST_ROOT/runtime/data/"

# 6. 安装单元文件（只装测试服两个，不碰生产单元）
step "6/8 安装单元文件"
cp "$KIT_DIR/sc_test_web.service" /etc/systemd/system/sc-test-web.service
cp "$KIT_DIR/sc_test_receiver.service" /etc/systemd/system/sc-test-receiver.service
systemctl daemon-reload
systemd-analyze verify /etc/systemd/system/sc-test-web.service \
    || fail "sc-test-web.service 校验失败"
systemd-analyze verify /etc/systemd/system/sc-test-receiver.service \
    || fail "sc-test-receiver.service 校验失败"
echo "两个单元校验通过"

# 7. 装后核查
step "7/8 装后核查"
bash "$KIT_DIR/sc_test_verify.sh" --kit-dir "$KIT_DIR" \
    || echo "警告：装后核查有失败项（见上方 FAIL 行），请处理后再启动"

# 8. 启动（默认不启动）
step "8/8 启动"
if [ "$START" -eq 1 ]; then
    systemctl enable --now sc-test-web.service sc-test-receiver.service
    sleep 3
    systemctl is-active --quiet sc-test-web.service && echo "sc-test-web 正在跑"
    systemctl is-active --quiet sc-test-receiver.service && echo "sc-test-receiver 正在跑"
    curl -sf -m 5 http://127.0.0.1:18880/health/ | head -c 200; echo
    curl -sf -m 5 http://127.0.0.1:18791/api/health | head -c 200; echo
else
    echo "未启动（默认；上线冻结期间不自动启动）。"
    echo "启动命令（铭浩点头后执行）："
    echo "  systemctl enable --now sc-test-web.service sc-test-receiver.service"
    echo "健康检查："
    echo "  curl http://127.0.0.1:18880/health/"
    echo "  curl http://127.0.0.1:18791/api/health"
    echo "回滚（删测试服）：systemctl disable --now sc-test-web sc-test-receiver；"
    echo "  rm /etc/systemd/system/sc-test-*.service；systemctl daemon-reload；rm -rf $TEST_ROOT"
fi
echo
echo "安装完成（未启动）。"
