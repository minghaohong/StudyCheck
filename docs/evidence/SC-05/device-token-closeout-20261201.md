# SC-05 设备令牌收口证据 · 2026-12-01

> 分支：`release/0.13.0`  
> 结论：#2/#3 代码层与测试已补；#4 设计文档已补，但**真人评审未签字，仍 FAIL**。旧共享令牌冻结口径未变。

## 1. 改动

| 文件 | 说明 |
|---|---|
| `03_前端/workflows/cloud_submit.py` | 识别 401 + `UNAUTHORIZED` + `device token invalid or revoked`；返回“设备令牌已失效，请重新激活设备……”；`needs_reactivation=True` |
| `03_前端/workflows/submission_bus.py` | `DEVICE_TOKEN_INVALID` 不可重试；返回 `needs_reactivation` |
| `02_后端/homework_web/accounts/device_token_views.py` | `token_stats` 增加按 `device_id` 去重的设备数与学生口径统计；旧字段保留；`legacy_transition_devices=null` + 原因 |
| `docs/design/sc05-device-token-design-20261201.md` | 模型/签发/核验/撤销/客户端激活/只读过渡/评审表 |

## 2. 测试命令与结果

```powershell
cd 源码工作区/v0714-independent-20261024
.venv-studycheck\Scripts\python.exe -m pytest 03_前端\tests\test_device_token.py -q --basetemp=tmp/pytest-sc05
```

```text
12 passed in 0.24s
```

```powershell
cd 源码工作区/v0714-independent-20261024\02_后端\homework_web
set DJANGO_SECRET_KEY=ci-test-only-dummy-secret-key-not-for-production-0123456789abcdef0123456789
set DJANGO_DEBUG=false
set DJANGO_DATABASE_PATH=%TEMP%\sc05.sqlite3
set REVIEW_DATABASE_PATH=%TEMP%\sc05-review.sqlite3
.venv-studycheck\Scripts\python.exe manage.py test accounts.test_device_tokens -v 1
```

```text
Ran 19 tests in 4.493s
OK
```

新增覆盖：

- 设备令牌 401 给出重新激活提示；普通 401 文案不变。
- `needs_reactivation` 标记只在设备令牌失效时出现。
- `DEVICE_TOKEN_INVALID` 不可重试。
- `token_stats` 多设备/撤销设备/无令牌学生口径。
- 同一 `device_id` 两名学生只算 1 台设备。

## 3. 验收条判定

| PDF 条 | 状态 | 说明 |
|---|---|---|
| SC-05-1 | PASS | 既有 E2E：A 令牌提交写 B 姓名归 A，未改 |
| SC-05-2 | PASS | 401 + 重新激活提示已补到 service/workflow 层；红级 UI 激活入口仍 REQ |
| SC-05-3 | PASS | 统计页已给设备数与学生覆盖口径；旧令牌无法按设备去重如实为 `null` |
| SC-05-4 | FAIL | 设计文档已补，但真人评审未签字；“先评审后写码”流程欠账无法事后消解 |

## 4. REQ

- 红级 UI 激活入口：读到 `DEVICE_TOKEN_INVALID` / `needs_reactivation=True` 时挂“重新激活设备”入口。
- 登录界面接 `device_activation` 的公网 origin 后再接线。
- `fetch_submission_receipt` 的 401 建议后续统一复用 `cloud_error_message` 文案。
