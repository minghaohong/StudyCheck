# SC-05 设备令牌设计与评审记录（2026-12-01）

- 状态：设计文档已补；评审结论 **BLOCKED，待评审人签字**（见第 8 节，无真人评审，不编造）。
- 任务：SC-05 设备令牌三处收口（PDF 验收 SC-05-2 / SC-05-3 / SC-05-4）。
- 冻结口径（不动）：旧共享令牌（receiver 的 `api_token` / `admin_token` / `legacy_api_token`）一律不停、不改；设备令牌是新增的第二条认证路，只做加法；过渡期内两者并存。上线冻结：不发版、不部署、不动生产服务与数据库。

## 1. 模型

### 1.1 `DeviceToken`（`02_后端/homework_web/accounts/models.py:66`）

| 字段 | 说明 |
|---|---|
| `user`（FK，`related_name="device_tokens"`） | 绑定的账号；归属以 Django 账号为准 |
| `device_id`（CharField，≤128） | 客户端生成的设备 UUID，首次激活时上报 |
| `device_label`（≤120，可空） | 设备备注 |
| `token_hash`（SHA-256，unique） | 只存摘要；令牌原文只在签发时返回一次，库里、日志里都没有原文 |
| `auth_mode`（`password` / `activation_code`） | 签发方式 |
| `created_at` / `last_used_at` | 签发时间 / 最后使用时间 |
| `revoked_at`（可空） | 撤销时间；`is_active` = `revoked_at is None` |

关键方法：

- `issue(user, device_id, auth_mode, device_label="")`：`secrets.token_urlsafe(32)` 生成原文；**同一（学生，设备）重领时先撤销该设备上旧的有效令牌**——一台设备同时只认一个令牌；返回 `(instance, raw)`。
- `revoke()`：写 `revoked_at`（幂等，已撤销的不重复写）。
- `mark_used()`：写 `last_used_at`。
- `hash_token(raw)`：SHA-256 摘要。

### 1.2 `ActivationCode`（同文件 `:138`）

| 字段 | 说明 |
|---|---|
| `user`（FK） | 激活码发给的学生 |
| `code_hash`（SHA-256，unique） | 只存摘要 |
| `created_by`（FK，可空） | 发放人（老师/管理员） |
| `created_at` / `expires_at` / `used_at` | 发放 / 过期 / 使用时间 |

关键方法：`create_code(user, created_by=None, ttl_hours=72)` 生成 10 位激活码（字母表去掉易混淆的 `0/O/1/I/L`），原文只返回一次；`is_usable()` = 未使用且未过期；`mark_used()` 写 `used_at`。

迁移：`02_后端/homework_web/accounts/migrations/0002_activationcode_devicetoken.py`。

## 2. 签发路径

`POST /api/auth/device-tokens/`（`device_token_views.issue_device_token`，路由名 `device-token-issue`）：

1. 入参 `{username, device_id}` + `password` 或 `activation_code`；缺 `device_id` 回 400。
2. 限流：同一 IP + 用户名 10 分钟内失败 ≥10 次回 429（`ISSUE_FAIL_LIMIT` / `ISSUE_FAIL_WINDOW_SECONDS`，Django cache 计数）。
3. 密码方式：`authenticate()`；激活码方式：按 `code_hash` 查码，校验归属用户一致且 `is_usable()`，通过后 `mark_used()`（一次用完）。
4. 失败时故意不区分“账号不存在 / 密码错 / 激活码错”，统一 401 `invalid_credentials`，避免枚举账号。
5. 成功：`DeviceToken.issue()`，200 返回 `{ok, token(原文，仅此一次), device_id, auth_mode, created_at}`。

管理侧：`accounts/admin.py` 可查 `user / device_id / auth_mode / created_at / last_used_at / revoked_at`。

## 3. 核验路径（接收端 → Django）

客户端提交时带 `X-Device-Token` 头（见第 5 节）。接收端（`02_后端/receiver/device_auth.py`）：

1. 共享令牌先过；只有共享令牌通过后才看 `X-Device-Token`。
2. 无头：走旧路，`auth_method="legacy"`。
3. 有头：`resolve_device_identity()` 调 Django `POST /api/auth/device-tokens/verify/`（`device_token_views.verify_device_token`，路由名 `device-token-verify`），请求头 `X-Internal-Secret` 必须等于环境变量 `DEVICE_TOKEN_VERIFY_SECRET`（现读现用，不进 settings、不进代码、不进日志；未配置时接口直接 503，功能关闭；密钥错回 403）。
4. 核验通过：返回 `{user_id, username, student_name, school_name, role, device_id}`；`apply_device_identity()` 按令牌归属改写提交里的学生身份（`student_id` 取账号 username，`student_name` / `school_name` 取 Profile；请求体里的姓名一律作废——A 的令牌写 B 的姓名，入库仍是 A）。
5. 核验失败（未知、已撤销、核验接口未配置或暂时不通）：接收端直接回 **401** `{"success": false, "error_code": "UNAUTHORIZED", "message": "device token invalid or revoked"}`，**fail-closed，绝不退回旧路**。
6. 核验结果短时缓存：通过缓存 60 秒（撤销最多 60 秒后生效），失败缓存 10 秒。
7. 提交量按天、按认证方式记进接收端 `device_auth_daily_counts` 表（`device_auth.record_auth_submissions`），供 Django 统计页读；记数失败绝不影响提交主流程。

## 4. 撤销与列表

- `POST /api/auth/device-tokens/<int:token_id>/revoke/`（`revoke_device_token`，需登录）：本人或管理员可操作；他人回 403；撤销后该令牌下次请求即 401（受 60 秒核验缓存影响，最多延迟 60 秒）。
- `GET /api/auth/device-tokens/list/`（`list_device_tokens`，需登录）：列出本人名下令牌的元数据（`id / device_id / device_label / auth_mode / created_at / last_used_at / revoked_at / is_active`），永远不返回令牌原文。

## 5. 客户端激活路径

`03_前端/services/device_activation.py`：

- `ensure_device_id()`：本机设备标识，一次生成、存在 `user_data/config/client_settings.json` 里，换版本、重装都不变；丢了就等于换了一台设备，需要重新激活。
- `request_device_token(base_url, username, password="", activation_code="", device_id, device_label="")`：向 Django `POST /api/auth/device-tokens/` 领令牌；绝不抛异常，失败返回 `{"ok": False, "error": ...}`；原文由调用方自己存进 `client_settings.json` 的 `device_token`（本文件不写配置，只返回）。
- 配置：`device_token` / `device_id` 进 `client_settings.json`，系统下发配置不能覆盖 `device_token`（不在 `MANAGED_CONNECTION_KEYS` 里）。
- 提交：有 `device_token` 时提交带 `X-Device-Token` 头（`workflows/cloud_submit.py: post_review_results_json`、`fetch_submission_receipt`），没有时不带；共享令牌（`Authorization: Bearer`）仍照常带。
- 注意：Django 的公网 origin 目前未定（客户端 `backend_base_url` 指向的是接收端，不是 Django）；`base_url` 由调用方传入，登录界面接线是上线前的待办（见 REQ-2）。

## 6. 只读过渡（旧令牌）

- 接收端配置开关 `legacy_token_read_only`（`receiver_server.py:132`，默认 `False`）。
- 开关打开后，旧共享令牌提交回 **403** `{"success": false, "error_code": "LEGACY_TOKEN_READ_ONLY", "message": "shared token is read-only during the migration window; activate a device token"}`（两个提交入口 `:2704`、`:3254` 均有）。
- 客户端 403 文案（`cloud_submit.cloud_error_message`）：“云端已切换到设备令牌：旧共享凭证只读，请在客户端激活设备令牌后再提交。”
- 开关关闭时旧路原样可用；**本次收口不改变开关状态，不停任何旧令牌**。

## 7. 当前实现与 PDF 验收差异（2026-12-01 本次收口后）

| PDF 条 | 验收标准（摘要） | 收口前状态 | 本次收口后 |
|---|---|---|---|
| SC-05-1 | A 令牌提交写 B 姓名归 A | PASS（`receiver/test_device_auth.py` 12 项 E2E） | 未动，已 PASS |
| SC-05-2 | 撤销设备 401 + 客户端重新激活提示 | FAIL：401 已实现；客户端无重新激活提示（`cloud_submit.py` 仅 403 文案） | **已补（service/workflow 层）**：`cloud_error_message` 对 401 + `UNAUTHORIZED` + message 含 `device token` 返回“设备令牌已失效，请重新激活设备：……本地作业数据不会删除，也不会自动登录。”；`post_review_results_json` 置 `needs_reactivation=True`；`submission_bus._send_one` 写出 `error_code="DEVICE_TOKEN_INVALID"`（不可重试，进 DEAD，不进重试队列）；其余 401（共享令牌错）仍走原通用文案，不误导。红级 UI 里的激活入口按钮见 REQ-1 |
| SC-05-3 | 老版本只读过渡 + 旧令牌设备数统计页 | FAIL：只读开关在；统计页给的是提交量非设备数（`device_token_views.py` 旧 `:225-228`） | **已补（统计口径）**：`token_stats` 新增按 `device_id` 去重的 `devices_active` / `devices_revoked`，以及 `students_total` / `students_with_active_device` / `students_without_device_token`；旧字段（`device_tokens_active` 等令牌行数、`legacy_submissions_7d` / `device_submissions_7d` 提交量趋势）全部保留。`legacy_transition_devices` 给 `null` + 原因，见下 |
| SC-05-4 | 先设计评审后写码 | FAIL：无任何 SC-05 设计文档（`git ls-tree` 0 命中） | **本文档即补流程欠账**；但评审结论为 BLOCKED（见第 8 节），待真人评审签字后才算闭环 |

### 关于 `legacy_transition_devices: null`（不编数字）

旧共享令牌的请求不带任何设备标识，Django 库和接收端日计数表（`device_auth_daily_counts`，只有 `day / auth_method / submissions`）里都没有旧令牌的设备维度，**旧令牌设备数在现有数据里算不出来**。本次如实给 `null` + `legacy_transition_note`（“旧共享令牌不带设备标识，无法按设备去重；过渡期以 `legacy_submissions_7d` 提交量趋势跟踪。”），与 M1 盘点结论一致。过渡期仍以提交量趋势跟踪；若以后要真设备数，需接收端先落设备维度的埋点（不在本次范围内，不擅自改接收端入库）。

## 8. 评审表

| 项 | 内容 |
|---|---|
| 设计人 | 洪铭浩 / AI 主控 |
| 评审人 | （待签字） |
| 日期 | — |
| 结论 | **BLOCKED，待评审人签字** |

说明：本次只补了设计文档与评审表骨架；无真人评审，不编造评审人姓名、日期与结论。评审人签字后，SC-05-4 才算闭环。

## 9. 本次改动清单（2026-12-01）

| 文件 | 改动 |
|---|---|
| `源码工作区/v0714-independent-20261024/03_前端/workflows/cloud_submit.py` | `cloud_error_message` 增加设备令牌失效 401 分支；新增 `is_device_token_invalid()`；`post_review_results_json` 的 HTTPError 分支置 `needs_reactivation=True` |
| `源码工作区/v0714-independent-20261024/03_前端/workflows/submission_bus.py` | `_send_one` 失败分支：`needs_reactivation` 时 `error_code="DEVICE_TOKEN_INVALID"`、`retryable=False`，返回字典带 `needs_reactivation` |
| `源码工作区/v0714-independent-20261024/02_后端/homework_web/accounts/device_token_views.py` | `token_stats` 增加按 `device_id` 去重的设备数与学生口径字段；`legacy_transition_devices: null` + 原因；新增 `_student_base()`（学生 = Profile 角色学生且非 staff/superuser，因管理员账号也会自动建一条学生角色 Profile）；旧字段全部保留 |
| `源码工作区/v0714-independent-20261024/02_后端/homework_web/accounts/test_device_tokens.py` | `TokenStatsTests` 增加 2 例：多设备同学生 + 撤销设备 + 无令牌学生；同一 `device_id` 两名学生只算 1 台设备 |
| `源码工作区/v0714-independent-20261024/03_前端/tests/test_device_token.py` | 增加 4 例：401 设备令牌失效文案；401 通用文案不变；401 置 `needs_reactivation`；通用 401 不置标记 |
| 本文件 | 新建（SC-05-4 流程欠账补文档） |
| `docs/evidence/SC-05/device-token-closeout-20261201.md` | 新建（收口证据 + 测试原始输出） |

未改动：`urls.py` / `settings.py`（无新路由，统计复用已有 `device-token-stats`）；`index.html` / `web_desktop_app.py`（红级文件）；接收端入库与只读开关状态；生产服务与数据库。

## 10. REQ 清单（需负责人定夺，不直接改红级文件）

- **REQ-1**：红级 UI 激活入口——可靠性中心（`web_desktop_app.py` 侧）读到 `error_code="DEVICE_TOKEN_INVALID"` / `needs_reactivation=True` 的失败记录时，挂一个“重新激活设备”入口（调已有 `device_activation.request_device_token` 接线），点开后走账号密码或一次性激活码领新令牌；入口只提示、不自动删本地数据、不自动登录。涉及红级文件，需负责人点头。
- **REQ-2**：登录界面接线 `device_activation`（模块 docstring 已注明的上线前待办：Django 公网 origin 未定，`base_url` 目前由调用方传入）。
- **REQ-3**：`fetch_submission_receipt`（回执反查）的 401 只报 `云端返回 HTTP 401`，未复用 `cloud_error_message` 的设备令牌文案；建议后续统一复用，属同步路径的同类提示缺口，本次未动（避免扩大改动面）。

## 11. 关键文件路径与测试命令

关键文件：

- `D:\Dev\StudyCheck\源码工作区\v0714-independent-20261024\02_后端\homework_web\accounts\models.py`（`DeviceToken` / `ActivationCode`）
- `D:\Dev\StudyCheck\源码工作区\v0714-independent-20261024\02_后端\homework_web\accounts\device_token_views.py`（签发 / 核验 / 撤销 / 列表 / 统计）
- `D:\Dev\StudyCheck\源码工作区\v0714-independent-20261024\02_后端\homework_web\accounts\urls.py`（路由：`device-token-issue` / `device-token-verify` / `device-token-list` / `device-token-revoke` / `device-token-stats`）
- `D:\Dev\StudyCheck\源码工作区\v0714-independent-20261024\02_后端\receiver\device_auth.py`（接收端核验与归属改写）
- `D:\Dev\StudyCheck\源码工作区\v0714-independent-20261024\02_后端\receiver\receiver_server.py`（401 / 403 回包点：`:2704`、`:3254`、`:3708`）
- `D:\Dev\StudyCheck\源码工作区\v0714-independent-20261024\03_前端\services\device_activation.py`（客户端激活助手）
- `D:\Dev\StudyCheck\源码工作区\v0714-independent-20261024\03_前端\workflows\cloud_submit.py`（提交与 401/403 文案）
- `D:\Dev\StudyCheck\源码工作区\v0714-independent-20261024\03_前端\workflows\submission_bus.py`（提交总线，`_send_one`）

测试命令（Python：`D:\Dev\StudyCheck\.venv-studycheck\Scripts\python.exe`；后端测试环境变量见 `~/workspace/tools/workbuddy-muse-bridge/run_local_ci.py` 的 CI 口径：`DJANGO_SECRET_KEY` 测试专用假密钥、`DJANGO_DEBUG=false`，两个库路径指向系统临时目录，不碰仓库真实库文件）：

```bat
:: 后端：设备令牌 Django 侧（含本次新增 2 例）
cd /d D:\Dev\StudyCheck\源码工作区\v0714-independent-20261024\02_后端\homework_web
D:\Dev\StudyCheck\.venv-studycheck\Scripts\python.exe manage.py test accounts.test_device_tokens -v 2

:: 后端回归：accounts 全套
D:\Dev\StudyCheck\.venv-studycheck\Scripts\python.exe manage.py test accounts -v 1

:: 学生端：设备令牌前端侧（含本次新增 4 例）
:: 注意：不要直接点名单文件（pytest 收集时 services 不在 sys.path 上）；
:: 按 CI 做法跑目录级收集，再用 -k 圈定。
cd /d D:\Dev\StudyCheck\源码工作区\v0714-independent-20261024
D:\Dev\StudyCheck\.venv-studycheck\Scripts\python.exe -m pytest 03_前端\tests -v -k device_token

:: 学生端回归：03_前端\tests 全套
D:\Dev\StudyCheck\.venv-studycheck\Scripts\python.exe -m pytest 03_前端\tests -q

:: 接收端：设备令牌 E2E（SC-05-1 既有证据，本次未动接收端，仅复核）
cd /d D:\Dev\StudyCheck\源码工作区\v0714-independent-20261024\02_后端\receiver
D:\Dev\StudyCheck\.venv-studycheck\Scripts\python.exe -m pytest test_device_auth.py -v
```

证据：`D:\Dev\StudyCheck\docs\evidence\SC-05\device-token-closeout-20261201.md`（测试原始输出）。
