# SC-33 #2 后台配置端点 · 后端实现证据（2026-12-01）

> 执行人：sc33-config agent + WorkBuddy 主控｜分支：release/0.13.0  
> 结论：**后台入口 + 落库链路读配置 PASS**。学生端/真机一致性（#3）仍未闭合，不在此声明。

## 交付物

| 文件 | 说明 |
|---|---|
| `源码工作区/v0714-independent-20261024/02_后端/homework_web/dashboard/sc33_config.py` | 新增。GET/POST `/teacher/api/sc33-params`；`@roles_required("teacher", "admin")`；未豁免 CSRF |
| `源码工作区/v0714-independent-20261024/02_后端/homework_web/dashboard/urls.py` | 主控已落 `/teacher/api/sc33-params` 路由 |
| `源码工作区/v0714-independent-20261024/02_后端/homework_web/dashboard/tests_sc33_config.py` | 新增。11 个用例 |
| `源码工作区/v0714-independent-20261024/02_后端/receiver/timer_store.py` | 主控接线：`effective_params()` 让 `apply_heartbeat` 读取后台配置；调用方显式覆盖仍优先 |
| `docs/evidence/SC-33/backend-config-test-20261201.log` | 测试原始输出（-v 2） |
| `docs/evidence/SC-33/backend-config-20261201.json` | 机器可读结论 |

## 实现要点

- **不改判定算法**：参数校验、配置落盘、审计追加全部复用 `receiver/timer_store.py` 的 `load_decision_params` / `update_decision_params`；`_validate_param_updates` 先校验后写盘，非法字段/越界抛 `ValueError` → 400，不产生审计记录。仅接受 receiver 的 `PARAM_FIELD_NAMES` 五个字段。
- **配置路径**：环境变量 `SC33_DECISION_PARAMS_PATH` 优先；默认与评审库同目录（`review_results.db` 同级的 `timer_decision_config.json`，即 receiver 的 learning_sessions.db / 审计文件所在目录）。未改 settings.py（红级），未新增 settings 项。
- **审计**：每次合法修改由 receiver `update_decision_params` 追加一条 JSONL（rule_version / changed_at / actor / reason / changes{from,to}）；GET 返回 `last_audit`。actor 取登录用户名。
- **运行时接线（主控）**：`apply_heartbeat` 现调用 `effective_params(db_path)`；空档阈值、交互窗口、倍速上限、重复次数、缺字段策略均可来自后台配置。调用方显式 `heartbeat_gap_threshold` 覆盖时仍优先；配置损坏/越界由 `load_decision_params` 收敛为默认值，绝不让学生心跳失败。
- **timer_store 装载**：importlib 按文件路径装载 receiver/timer_store.py，不污染 sys.path（receiver 目录有 device_auth 等易撞名顶层模块）。
- **权限**：与 `telemetry_visibility` 同款 `roles_required("teacher", "admin")`；未登录 302 跳登录，student 403。

## 测试证据

命令（homework_web 目录）：

```bash
export DJANGO_SECRET_KEY="ci-test-only-dummy-secret-key-not-for-production-0123456789abcdef0123456789"
export DJANGO_DEBUG="false"
export DJANGO_DATABASE_PATH="/d/Dev/StudyCheck/tmp/sc33.sqlite3"
export REVIEW_DATABASE_PATH="/d/Dev/StudyCheck/tmp/sc33-review.sqlite3"
/d/Dev/StudyCheck/.venv-studycheck/Scripts/python.exe manage.py test dashboard.tests_sc33_config -v 1
```

```text
Found 11 test(s).
System check identified no issues (0 silenced).
Ran 11 tests in 1.348s
OK
Destroying test database for alias 'default'...
```

SC-33 专项回归：

```text
py -3.14 -m unittest receiver.test_timer_decision_sc33 -v
Ran 18 tests in 0.328s
OK
```

## 边界与未闭合项

- SC-33 #3 学生端与真机一致性仍 BLOCKED，与后端配置入口无关。
- 真实部署环境需确认 receiver 进程可读 `SC33_DECISION_PARAMS_PATH` 或评审库同目录配置文件；权限不足时配置读取会回默认值并继续运行。
