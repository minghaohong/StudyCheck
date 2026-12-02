# SC-05 设备令牌收口证据（2026-12-01）

- 任务：`20261201-0458-sc05-device-token.md`（SC-05 设备令牌三处收口）
- 执行：Muse（夏望），2026-12-01 05:10–05:35（MING 本机）
- 结论：**三项全部收口，测试全绿**。SC-05-2 / SC-05-3 的代码与测试已落地；SC-05-4 的设计文档已补，但评审结论为 **BLOCKED，待评审人签字**（无真人评审，不编造），待签字后才算闭环。
- 设计文档：`D:\Dev\StudyCheck\docs\design\sc05-device-token-design-20261201.md`

## 1. 收口结论

| PDF 条 | 验收标准（摘要） | 收口前 | 收口后 |
|---|---|---|---|
| SC-05-1 | A 令牌提交写 B 姓名归 A | PASS | 未动；接收端 E2E 12 项复跑仍 PASS（作业 05） |
| SC-05-2 | 撤销设备 401 + 客户端重新激活提示 | FAIL：401 已实现，客户端无重新激活提示 | **已补**：`cloud_submit.cloud_error_message` 对 401 + `UNAUTHORIZED` + message 含 `device token` 返回“设备令牌已失效，请重新激活设备：……本地作业数据不会删除，也不会自动登录。”；`post_review_results_json` 置 `needs_reactivation=True`；`submission_bus._send_one` 写出 `error_code="DEVICE_TOKEN_INVALID"`（不可重试）；其余 401（共享令牌错）仍走原通用文案 |
| SC-05-3 | 老版本只读过渡 + 旧令牌设备数统计页 | FAIL：统计页给的是提交量非设备数 | **已补**：`token_stats` 新增按 `device_id` 去重的 `devices_active` / `devices_revoked`，以及 `students_total` / `students_with_active_device` / `students_without_device_token`；旧字段全部保留；`legacy_transition_devices` 给 `null` + 原因（旧令牌无设备标识，算不出，不编数字） |
| SC-05-4 | 先设计评审后写码 | FAIL：无任何 SC-05 设计文档 | **文档已补**，评审表结论 BLOCKED，待评审人签字 |

## 2. 改动清单

| 文件 | 改动 |
|---|---|
| `源码工作区/v0714-independent-20261024/03_前端/workflows/cloud_submit.py` | `cloud_error_message` 增加设备令牌失效 401 分支；新增 `is_device_token_invalid()`；`post_review_results_json` 的 HTTPError 分支置 `needs_reactivation=True` |
| `源码工作区/v0714-independent-20261024/03_前端/workflows/submission_bus.py` | `_send_one` 失败分支：`needs_reactivation` 时 `error_code="DEVICE_TOKEN_INVALID"`、`retryable=False`，返回字典带 `needs_reactivation` |
| `源码工作区/v0714-independent-20261024/02_后端/homework_web/accounts/device_token_views.py` | `token_stats` 增加按 `device_id` 去重的设备数与学生口径字段；`legacy_transition_devices: null` + 原因；新增 `_student_base()`（学生 = Profile 角色学生且非 staff/superuser）；旧字段全部保留 |
| `源码工作区/v0714-independent-20261024/02_后端/homework_web/accounts/test_device_tokens.py` | `TokenStatsTests` 增加 2 例 |
| `源码工作区/v0714-independent-20261024/03_前端/tests/test_device_token.py` | 增加 4 例 |
| `docs/design/sc05-device-token-design-20261201.md` | 新建 |
| 本文件 | 新建 |

`git diff --stat`（仅上述 5 个修改文件）：

```text
 .../homework_web/accounts/device_token_views.py    | 56 +++++++++++++++++-
 .../homework_web/accounts/test_device_tokens.py    | 48 +++++++++++++++
 .../03_前端/tests/test_device_token.py             | 68 ++++++++++++++++++++++
 .../03_前端/workflows/cloud_submit.py              | 34 +++++++++++
 .../03_前端/workflows/submission_bus.py            |  8 +++
 5 files changed, 212 insertions(+), 2 deletions(-)
```

未改动：`urls.py` / `settings.py`（无新路由，统计复用已有 `device-token-stats`）；`index.html` / `web_desktop_app.py`（红级文件）；接收端入库与只读开关状态；生产服务与数据库；未 commit、未 push。

## 3. 测试汇总（第二轮，全绿）

Python：`D:\Dev\StudyCheck\.venv-studycheck\Scripts\python.exe`（Python 3.14.10 / pytest 9.2.0）。
后端环境变量与本地 CI 同口径：`DJANGO_SECRET_KEY` 测试专用假密钥、`DJANGO_DEBUG=false`，两个库路径指向系统临时目录，不碰仓库真实库文件。
运行器：`C:\Users\hong2\workbuddy-muse\run_sc05_tests.py`（仿 `run_local_ci.py` 的 WMI 脱离模式）。
原始日志：`D:\Dev\StudyCheck\tmp\sc05-20261201\`（每作业一个 `.log` + `summary.json` + `STATUS.txt`）。

| 作业 | 命令 | 退出码 | 结果 |
|---|---|---|---|
| 01-backend-device-tokens | `manage.py test accounts.test_device_tokens -v 2`（`02_后端/homework_web`） | 0 | **19 tests, OK**（17 旧 + 2 新） |
| 02-backend-accounts | `manage.py test accounts -v 1` | 0 | **27 tests, OK** |
| 03-frontend-device-token | `pytest 03_前端\tests -v -k device_token` | 0 | **12 passed**（8 旧 + 4 新） |
| 04-frontend-all | `pytest 03_前端\tests -q` | 0 | **355 passed** |
| 05-receiver-device-auth | `pytest test_device_auth.py -v`（`02_后端/receiver`） | 0 | **12 passed** |

## 4. 测试原始输出

### 4.1 作业 01：后端设备令牌（19 tests, OK）

```text
CMD: D:\Dev\StudyCheck\.venv-studycheck\Scripts\python.exe manage.py test accounts.test_device_tokens -v 2
CWD: D:\Dev\StudyCheck\源码工作区\v0714-independent-20261024\02_后端\homework_web

Found 19 test(s).
...
test_issue_requires_device_id (accounts.test_device_tokens.IssueDeviceTokenTests.test_issue_requires_device_id) ... ok
test_issue_with_activation_code_then_reuse_is_401 (accounts.test_device_tokens.IssueDeviceTokenTests.test_issue_with_activation_code_then_reuse_is_401) ... ok
test_issue_with_expired_code_is_401 (accounts.test_device_tokens.IssueDeviceTokenTests.test_issue_with_expired_code_is_401) ... ok
test_issue_with_other_users_code_is_401 (accounts.test_device_tokens.IssueDeviceTokenTests.test_issue_with_other_users_code_is_401) ... ok
test_issue_with_password_returns_token_once_and_stores_only_hash (accounts.test_device_tokens.IssueDeviceTokenTests.test_issue_with_password_returns_token_once_and_stores_only_hash) ... ok
test_issue_with_wrong_password_is_401 (accounts.test_device_tokens.IssueDeviceTokenTests.test_issue_with_wrong_password_is_401) ... ok
test_reissue_same_device_revokes_old_token (accounts.test_device_tokens.IssueDeviceTokenTests.test_reissue_same_device_revokes_old_token) ... ok
test_list_never_returns_raw_token (accounts.test_device_tokens.RevokeAndListTests.test_list_never_returns_raw_token) ... ok
test_other_student_cannot_revoke (accounts.test_device_tokens.RevokeAndListTests.test_other_student_cannot_revoke) ... ok
test_owner_can_revoke_and_token_stops_verifying (accounts.test_device_tokens.RevokeAndListTests.test_owner_can_revoke_and_token_stops_verifying) ... ok
test_stats_counts_device_tokens (accounts.test_device_tokens.TokenStatsTests.test_stats_counts_device_tokens) ... ok
test_stats_counts_devices_not_submissions (accounts.test_device_tokens.TokenStatsTests.test_stats_counts_devices_not_submissions) ... ok
test_stats_requires_staff (accounts.test_device_tokens.TokenStatsTests.test_stats_requires_staff) ... ok
test_stats_shared_device_id_counts_once (accounts.test_device_tokens.TokenStatsTests.test_stats_shared_device_id_counts_once) ... ok
test_verify_returns_identity (accounts.test_device_tokens.VerifyDeviceTokenTests.test_verify_returns_identity) ... ok
test_verify_revoked_token_is_401 (accounts.test_device_tokens.VerifyDeviceTokenTests.test_verify_revoked_token_is_401) ... ok
test_verify_unknown_token_is_401 (accounts.test_device_tokens.VerifyDeviceTokenTests.test_verify_unknown_token_is_401) ... ok
test_verify_with_wrong_secret_is_403 (accounts.test_device_tokens.VerifyDeviceTokenTests.test_verify_with_wrong_secret_is_403) ... ok
test_verify_without_secret_configured_is_503 (accounts.test_device_tokens.VerifyDeviceTokenTests.test_verify_without_secret_configured_is_503) ... ok

----------------------------------------------------------------------
Ran 19 tests in 4.749s

OK
System check identified no issues (0 silenced).
```

### 4.2 作业 03：前端设备令牌（12 passed）

```text
CMD: D:\Dev\StudyCheck\.venv-studycheck\Scripts\python.exe -m pytest 03_前端\tests -v -k device_token
CWD: D:\Dev\StudyCheck\源码工作区\v0714-independent-20261024

03_前端/tests/test_device_token.py::test_config_carries_device_token_and_device_id PASSED [  8%]
03_前端/tests/test_device_token.py::test_system_config_cannot_overwrite_device_token PASSED [ 16%]
03_前端/tests/test_device_token.py::test_submit_sends_device_token_header PASSED [ 25%]
03_前端/tests/test_device_token.py::test_submit_without_device_token_sends_no_device_header PASSED [ 33%]
03_前端/tests/test_device_token.py::test_request_device_token_posts_password_flow PASSED [ 41%]
03_前端/tests/test_device_token.py::test_request_device_token_needs_credential PASSED [ 50%]
03_前端/tests/test_device_token.py::test_ensure_device_id_is_stable PASSED [ 58%]
03_前端/tests/test_device_token.py::test_cloud_error_message_legacy_read_only PASSED [ 66%]
03_前端/tests/test_device_token.py::test_cloud_error_message_device_token_invalid_401 PASSED [ 75%]
03_前端/tests/test_device_token.py::test_cloud_error_message_generic_unauthorized_unchanged PASSED [ 83%]
03_前端/tests/test_device_token.py::test_post_device_token_401_sets_needs_reactivation PASSED [ 91%]
03_前端/tests/test_device_token.py::test_post_generic_401_has_no_reactivation_flag PASSED [100%]
===================== 12 passed, 343 deselected in 0.35s ======================
```

### 4.3 其余作业关键行

```text
作业 02：Ran 27 tests in 6.387s / OK（accounts 全套回归）
作业 04：355 passed in 11.84s（03_前端\tests 全套回归）
作业 05：12 passed in 5.00s（receiver/test_device_auth.py，SC-05-1 既有 E2E）
```

## 5. 过程记录（第一轮失败 → 修复 → 第二轮全绿）

第一轮（05:26）3 个作业失败，均已定位并修复，不是放过：

1. **后端统计 1 例失败**：`test_stats_counts_devices_not_submissions` 报 `students_with_active_device` 为 2（期望 1）。原因：Django 反向 FK 的 `user__device_tokens__revoked_at__isnull=True` 会把“没有任何令牌的学生”也算进来（LEFT JOIN 的空行上 `revoked_at IS NULL` 为真）。修复：统计条件加 `user__device_tokens__isnull=False`，要求必须有一行令牌且其 `revoked_at` 为空。修复后第二轮通过。
2. **前端单文件收集失败**：`pytest 03_前端\tests\test_device_token.py -v` 报 `ModuleNotFoundError: No module named 'services'`。原因：单文件路径收集时 `03_前端` 不在 `sys.path` 上；按 CI 做法跑目录级收集则正常。修复：改跑 `pytest 03_前端\tests -v -k device_token`（目录收集 + `-k` 圈定），第二轮 12 passed。
3. **作业 02 同 1**：accounts 全套的唯一失败就是上述统计 1 例，修复后 27 tests OK。

## 6. REQ 清单（需负责人定夺，见设计文档第 10 节）

- **REQ-1**：红级 UI 激活入口——可靠性中心读到 `error_code="DEVICE_TOKEN_INVALID"` / `needs_reactivation=True` 时挂“重新激活设备”入口（调已有 `device_activation.request_device_token`），只提示、不自动删本地数据、不自动登录。涉及红级文件 `web_desktop_app.py` / `index.html`，需负责人点头。
- **REQ-2**：登录界面接线 `device_activation`（Django 公网 origin 未定，`base_url` 目前由调用方传入）。
- **REQ-3**：`fetch_submission_receipt`（回执反查）的 401 只报 `云端返回 HTTP 401`，未复用 `cloud_error_message` 的设备令牌文案；建议后续统一复用，本次未动。

## 7. 冻结合规

- 未发版、未部署、未动生产服务与数据库；测试只用内存测试库与系统临时目录。
- 旧令牌一枚没停：只读开关状态未改，旧共享令牌路径未动；设备令牌只做加法。
- 未改 `urls.py` / `settings.py` / `index.html` / `web_desktop_app.py`；未 commit、未 push。
- 结果文件里不含任何密码、token、密钥（测试用的 `ExamplePass2026!` / `test-shared-token` 等均为测试假值，与既有测试文件一致）。
