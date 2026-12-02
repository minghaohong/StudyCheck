#!/bin/bash
# sc_test_verify.sh — 测试服装后核查（M8 第 2 段）
#
# 只读核查（不启停服务、不写生产）。用法：
#   bash sc_test_verify.sh [--kit-dir DIR]
# 退出码：0 全部通过；1 有失败项。
set -u
KIT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
TEST_ROOT="/srv/studycheck/test"
FAIL=0

while [ $# -gt 0 ]; do
    case "$1" in
        --kit-dir) KIT_DIR="$2"; shift 2 ;;
        -h|--help) echo "用法：bash $0 [--kit-dir DIR]"; exit 0 ;;
        *) echo "未知参数：$1" >&2; exit 2 ;;
    esac
done

ok()   { echo "PASS: $1"; }
fail() { echo "FAIL: $1"; FAIL=1; }

echo "== 测试服装后核查（只读） =="

# 1. 单元文件存在且语法通过
for UNIT in sc-test-web.service sc-test-receiver.service; do
    if [ -f "/etc/systemd/system/$UNIT" ]; then
        if systemd-analyze verify "/etc/systemd/system/$UNIT" 2>/tmp/sc-test-verify-analyze.err; then
            ok "单元校验通过：$UNIT"
        else
            fail "单元校验失败：$UNIT（见 /tmp/sc-test-verify-analyze.err）"
        fi
    else
        fail "单元缺失：/etc/systemd/system/$UNIT（未安装）"
    fi
done

# 2. 测试库存在且是 SQLite 空库（migrate 已建）
for DB in accounts.sqlite3 review_results.sqlite3; do
    P="$TEST_ROOT/runtime/data/$DB"
    if [ -f "$P" ]; then
        if python3 -c "import sqlite3,sys; c=sqlite3.connect('file:$P?mode=ro', uri=True); c.execute('SELECT count(*) FROM sqlite_master'); print('sqlite ok')" 2>/dev/null | grep -q 'sqlite ok'; then
            ok "测试库是合法 SQLite：$P"
        else
            fail "测试库打不开或不是 SQLite：$P"
        fi
    else
        fail "测试库缺失：$P（migrate 未跑或失败）"
    fi
done

# 3. Django：check + 无未应用迁移（用测试 env，不碰生产）
if [ -f "$TEST_ROOT/secrets/test.env" ] && [ -f "$TEST_ROOT/current/cloud_services/homework_web/manage.py" ]; then
    if ( set -a; . "$TEST_ROOT/secrets/test.env"; set +a;
         cd "$TEST_ROOT/current/cloud_services/homework_web";
         "$TEST_ROOT/venv/bin/python" manage.py check >/tmp/sc-test-verify-check.log 2>&1 \
         && "$TEST_ROOT/venv/bin/python" manage.py migrate --check >>/tmp/sc-test-verify-check.log 2>&1 ); then
        ok "Django check 通过，且无未应用迁移"
    else
        fail "Django check 或 migrate --check 失败（见 /tmp/sc-test-verify-check.log）"
    fi
else
    fail "测试 env 或 manage.py 缺失，无法跑 Django check"
fi

# 4. 接收端配置：端口/路径/令牌都是测试服的
if [ -f "$TEST_ROOT/runtime/config/receiver.json" ]; then
    if python3 - "$TEST_ROOT" <<'PYEOF'
import json, sys
root = sys.argv[1]
cfg = json.load(open(f"{root}/runtime/config/receiver.json"))
assert cfg["port"] == 18791, f"port={cfg['port']}"
assert cfg["database_path"].startswith(root + "/"), cfg["database_path"]
assert cfg["teacher_feedback_db_path"].startswith(root + "/"), cfg["teacher_feedback_db_path"]
assert cfg["host"] == "127.0.0.1", cfg["host"]
assert len(cfg.get("api_token") or "") >= 32, "api_token 太短或为空"
assert len(cfg.get("admin_token") or "") >= 32, "admin_token 太短或为空"
assert cfg["api_token"] != cfg["admin_token"], "api/admin 令牌相同"
assert cfg["device_token_verify_url"].startswith("http://127.0.0.1:18880/"), cfg["device_token_verify_url"]
print("receiver config ok")
PYEOF
    then
        ok "接收端配置全是测试服值（端口 18791、测试库路径、令牌长度正常）"
    else
        fail "接收端配置检查失败（端口/路径/令牌有问题）"
    fi
else
    fail "接收端配置缺失：$TEST_ROOT/runtime/config/receiver.json"
fi

# 5. 隔离：已装的测试服文件里不得出现生产端口/路径/服务名
LEAKS=$(grep -R -F -e '127.0.0.1:18800' -e '127.0.0.1:18790' \
    -e '/srv/studycheck/current' -e '/srv/studycheck/runtime/data' \
    -e '/srv/studycheck/secrets/staging.env' \
    /etc/systemd/system/sc-test-web.service /etc/systemd/system/sc-test-receiver.service \
    "$TEST_ROOT/secrets/test.env" "$TEST_ROOT/runtime/config/receiver.json" 2>/dev/null || true)
if [ -n "$LEAKS" ]; then
    fail "已装测试服文件混入生产引用：$LEAKS"
else
    ok "已装测试服文件无生产端口/路径引用"
fi

# 6. 生产 7 服务仍在跑（装测试服不得影响生产）
PROD_DOWN=""
for SVC in studycheck-web studycheck-receiver studycheck-analytics studycheck-progress-portal studycheck-e-web studycheck-e-task-runner studycheck-collaboration-watcher; do
    systemctl is-active --quiet "$SVC" 2>/dev/null || PROD_DOWN="$PROD_DOWN $SVC"
done
if [ -n "$PROD_DOWN" ]; then
    fail "生产服务不在跑：$PROD_DOWN"
else
    ok "生产 7 服务仍在跑"
fi

# 7. 测试服端口状态：跑着就查健康，没跑就确认端口空闲
for PORT in 18880 18791; do
    if ss -tln 2>/dev/null | grep -q ":$PORT "; then
        ok "测试端口 $PORT 有监听（服务已启动）"
    else
        ok "测试端口 $PORT 空闲（服务未启动，符合默认只装不启动）"
    fi
done
if systemctl is-active --quiet sc-test-web.service 2>/dev/null; then
    if curl -sf -m 5 http://127.0.0.1:18880/health/ 2>/dev/null | grep -q '"ok": true'; then
        ok "测试服 /health/ 200 且 ok=true"
    else
        fail "测试服 web 已启动但 /health/ 不正常"
    fi
fi
if systemctl is-active --quiet sc-test-receiver.service 2>/dev/null; then
    if curl -sf -m 5 http://127.0.0.1:18791/api/health 2>/dev/null | grep -q .; then
        ok "测试服 /api/health 有响应"
    else
        fail "测试服 receiver 已启动但 /api/health 无响应"
    fi
fi

echo "== 装后核查结果：$([ "$FAIL" -eq 0 ] && echo 全部通过 || echo 有失败项) =="
exit "$FAIL"
