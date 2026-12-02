# SC-05-3 · 老版本只读过渡 + 旧令牌设备数统计页

- 日期：2026-12-01　分支：release/0.13.0（HEAD b423cca）　作者：SC-13 B 组实现 worker
- 结论：**PASS**（代码与测试均已在 HEAD 具备；本轮只做实跑验证，未改源码）

## 旧证据与现状

- 旧证据（PDF 审计）说统计页给的是提交量、非设备数（`device_token_views.py:225-228`）。
- 实查 HEAD：该口径已在提交 `8bf1274`（SC05/41 收口）改掉。
  `02_后端/homework_web/accounts/device_token_views.py` 的 `token_stats()` 现在返回：
  - `devices_active` / `devices_revoked`：按 `device_id` 去重的设备数
    （同一台设备多账号多令牌只算 1 台；一个学生多台设备时设备数 > 学生数）；
  - `device_tokens_active` / `device_tokens_revoked`：令牌行数（与设备数并列对照）；
  - `students_total` / `students_with_active_device` / `students_without_device_token`；
  - `legacy_transition_devices: null` + `legacy_transition_note`：旧共享令牌不带设备标识，
    给不出设备数，不编数字，过渡期仍以 `legacy_submissions_7d` 提交量趋势跟踪；
  - `legacy_submissions_7d` / `device_submissions_7d`：近 7 天新旧认证提交量
    （接收端日计数表不存在时为 `null`，不报错）。

## 测试覆盖（已存在，本轮实跑）

`02_后端/homework_web/accounts/test_device_tokens.py` 的 `TokenStatsTests`：

- `test_stats_counts_devices_not_submissions`：多设备同学生 + 撤销设备 + 无令牌学生，
  断言 `devices_active == 1`、`devices_revoked == 1`、学生口径 2/1/1、
  `legacy_transition_devices is None`；
- `test_stats_shared_device_id_counts_once`：两名学生同一 `device_id` 各领一令牌，
  令牌行 2 个、设备只算 1 台；
- `test_stats_counts_device_tokens`：令牌行数与提交量 `null` 的对照。

## 实跑命令与原始结果

工作目录 `源码工作区/v0714-independent-20261024/02_后端/homework_web`，
环境变量 `DJANGO_DEBUG=true`、
`DJANGO_SECRET_KEY=ci-test-only-dummy-secret-key-not-for-production`、
`DJANGO_DATABASE_PATH` 与 `REVIEW_DATABASE_PATH` 指向 `%TEMP%\sc13-test\`（不碰真实库）：

```
D:\Dev\StudyCheck\.venv-studycheck\Scripts\python.exe manage.py test accounts.test_device_tokens dashboard.tests_sc33_config dashboard.tests_md_library -v 1
```

- 退出码：**0**；耗时：约 10 秒（复跑两次：8.803s / 8.788s）。
- 关键输出行：`Ran 51 tests in 8.803s` / `OK`（51 = 设备令牌 19 + SC-33 17 + MD 库 15；
  其中设备令牌 19 个全部通过，含上述 3 个统计口径用例）。
- 基线（改动前同一命令）：`Ran 38 tests in 7.822s` / `OK`，退出码 0。

## 剩余动作

- 无。统计页路由与权限（仅 staff）未动；接收端日计数表仍由接收端 M6 改造后写，
  本地测试库无此表时提交量为 `null`，是预期行为。
