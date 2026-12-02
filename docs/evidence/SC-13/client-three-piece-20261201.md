# SC-13 客户端回传三件套收口（2026-12-01）

目标：本地测试全绿；不冒充服务端真投递（无服务端调用、无发版、无生产改动）。

## 改了什么

工作区：`D:\Dev\StudyCheck\源码工作区\v0714-independent-20261024\03_前端\`

### 1. 5 分钟定时补报 — `services/telemetry_sink.py`（扩展）

- 新增 `start_periodic_flush(interval_seconds=300)`：daemon 线程，进程退出不阻塞；
  同一进程只允许一个 flush 定时器（`_FLUSH_LOCK` + 线程存活检查，重复调用返回已运行状态，不另起线程）。
- 新增 `stop_periodic_flush(timeout=2.0)`：置 stop 事件 + join（最多等 2 秒），停后不再跑。
- 新增 `periodic_flush_status()`：返回 running / interval_seconds / started_at / last_flush_at /
  last_flush_result / failures，可审计；失败记 `logging.warning`，静默不影响学生。
- 非法间隔（≤0）直接 `ValueError`，不起线程。

### 2. 反馈包打包清单 — `services/feedback_bundle.py`（新增）

- `build_feedback_bundle()`：打包最近 3 份日志（按 mtime，`logs/` 下 `*.log`/`*.log.*`/`*.txt`）
  + `user_data/update_state.json` + 环境摘要（app_version / platform / python_version /
  telemetry_enabled / pending_events），输出 zip（含 `manifest.json`）。
- 排除：token / Authorization / 作答正文 / 参考答案 / `STUDYCHECK_EVAL_V1` /
  `STUDYCHECK_MD_SPEC`——文本逐行复用 `telemetry_sink.redact` 脱敏，敏感值不进包；
  清单 `excluded_markers` 列出被排除的标记名（审计用）。
- 限制：单文件 1MB（超限截断并标 `truncated`）、整包 5MB（超限记 `skipped_too_large`）。
- 每个 entry 有 name / kind / reason / size / sha256 / status / truncated；
  缺失文件记 `missing`、读失败记 `unreadable`，不断言、不抛错；全程不联网，断网不崩。

### 3. 关闭自动上报开关 — `services/telemetry_sink.py`（扩展）

- 新增 `set_enabled_persisted(value) -> bool` / `is_enabled_persisted() -> bool | None`，
  落在 `user_data/data/telemetry_config.json`（经 `path_context` 解析，
  测试用 `STUDYCHECK_USER_DATA_DIR` 覆盖，不硬编码绝对路径）；落盘失败返回 False，不抛错。
- 优先级：环境变量 `STUDYCHECK_TELEMETRY_ENABLED` > 持久化开关 > 运行时开关（默认开）。
  持久化关 → `report_event` / `report_feedback` 返回 None，零采集、零落盘、flush 零请求。

## 测试

- `tests/test_telemetry_sink.py`：原 9 例全过，新增 5 例（定时启动/停止/只启动一次、非法间隔、
  失败静默、持久化开关、环境变量优先于持久化开关）。
- `tests/test_feedback_bundle.py`：新增 5 例（包含日志与环境摘要、不含敏感标记、只取最近 3 份、
  文件缺失不崩、断网不崩、超大日志截断）。

## 禁改核对

未动 `index.html`、`web_desktop_app.py`、`settings.py`、`urls.py`、`migrations/**`、`.gitleaksignore`。
未发版、未部署、未动生产服务与数据库；未向服务端发任何真实请求（测试均 mock `_post` /
禁 socket）。

## 运行命令

```bat
cd /d D:\Dev\StudyCheck\源码工作区\v0714-independent-20261024\03_前端
python -m pytest tests/test_telemetry_sink.py tests/test_feedback_bundle.py -v
```

## 原始输出

```
============================= test session starts =============================
platform win32 -- Python 3.14.10, pytest-9.2.0, pluggy-1.7.0 -- C:\Users\hong2\AppData\Local\Programs\Python\Python314\python.exe
cachedir: .pytest_cache
rootdir: D:\Dev\StudyCheck\源码工作区\v0714-independent-20261024\03_前端
plugins: anyio-4.15.1
collecting ... collected 19 items

tests/test_telemetry_sink.py::test_report_event_single PASSED            [  5%]
tests/test_telemetry_sink.py::test_flush_batches_at_most_50 PASSED       [ 10%]
tests/test_telemetry_sink.py::test_dedup PASSED                          [ 15%]
tests/test_telemetry_sink.py::test_429_keeps_pending PASSED              [ 21%]
tests/test_telemetry_sink.py::test_offline_resend PASSED                 [ 26%]
tests/test_telemetry_sink.py::test_feedback_category_validation PASSED   [ 31%]
tests/test_telemetry_sink.py::test_disabled_zero_requests PASSED         [ 36%]
tests/test_telemetry_sink.py::test_feedback_package_is_desensitized PASSED [ 42%]
tests/test_telemetry_sink.py::test_crash_and_video_error_helpers PASSED  [ 47%]
tests/test_telemetry_sink.py::test_periodic_flush_starts_runs_once_and_stops PASSED [ 52%]
tests/test_telemetry_sink.py::test_periodic_flush_invalid_interval PASSED [ 57%]
tests/test_telemetry_sink.py::test_periodic_flush_failure_is_silent PASSED [ 63%]
tests/test_telemetry_sink.py::test_persisted_switch PASSED               [ 68%]
tests/test_telemetry_sink.py::test_env_overrides_persisted_switch PASSED [ 73%]
tests/test_feedback_bundle.py::test_bundle_includes_logs_state_and_env PASSED [ 78%]
tests/test_feedback_bundle.py::test_bundle_only_recent_three_logs PASSED [ 84%]
tests/test_feedback_bundle.py::test_bundle_missing_files_do_not_crash PASSED [ 89%]
tests/test_feedback_bundle.py::test_bundle_offline_does_not_crash PASSED [ 94%]
tests/test_feedback_bundle.py::test_bundle_truncates_oversize_log PASSED [100%]

============================= 19 passed in 1.94s ==============================
```

结论：19 passed，0 failed。
