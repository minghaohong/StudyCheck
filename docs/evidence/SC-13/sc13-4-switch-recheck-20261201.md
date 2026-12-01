# SC-13-4 复核证据 · 关闭自动上报后不再发送（2026-12-01）

- 复核人：SC-13 复核 worker（A2 组，只复核）
- 仓库：`D:\Dev\StudyCheck`，分支 `release/0.13.0`，HEAD `b423ccafbf523364aa011384e00d2d67401a6b77`
- 原结论：FAIL（未见开关）→ **本次复核：BLOCKED**
- 依据文件：`源码工作区/v0714-independent-20261024/03_前端/services/telemetry_sink.py`

## 结论

持久化开关实现与本地零请求测试属实，但验收要求的“抓包或服务端计数验证”不存在，
按 PDF 口径铁律判 **BLOCKED**。

## 查到的实现（已读源码）

- `set_enabled_persisted(value) -> bool` / `is_enabled_persisted() -> bool | None`，
  落盘 `user_data/data/telemetry_config.json`（经 `path_context` 解析，
  测试用 `STUDYCHECK_USER_DATA_DIR` 覆盖）；落盘失败返回 False，不抛错。
- 优先级：环境变量 `STUDYCHECK_TELEMETRY_ENABLED` > 持久化开关 > 运行时开关（默认开）。
- 关闭时：`report_event` / `report_feedback` 返回 None（零采集、零落盘），`flush()` 返回
  `{"sent": 0, ...}` 且 `_post()` 入口先判 `is_enabled()`（零请求）。

## 实跑测试（本次独立跑）

```text
cwd: D:\Dev\StudyCheck\源码工作区\v0714-independent-20261024\03_前端
命令：D:\Dev\StudyCheck\.venv-studycheck\Scripts\python.exe -m pytest tests/test_telemetry_sink.py tests/test_feedback_bundle.py -v
结果：19 passed in 1.72s，退出码 0
```

其中开关相关：`test_persisted_switch`（关 → 读回 False；开 → 读回 True）、
`test_env_overrides_persisted_switch`（环境变量优先于持久化开关）、
`test_disabled_zero_requests`（禁用态 mock `_post` 零请求）。

## 缺口（为什么不是 PASS）

验收操作是“关开关后抛异常，服务端计数不变”，证据形式是“抓包或服务端计数验证”。
本次核查：仓库内无任何真实服务端计数记录、无抓包记录；`plans/SC-13-verify.md` 亦承认
“真实服务端计数/抓包仍缺”。本地 mock 零请求证明的是客户端不发请求，
不等于服务端计数不变——两者是不同证据。

## 剩余动作（外部条件）

配置后端 URL/令牌后：关闭开关 → 触发异常 → 核服务端计数不变（或抓包确认无上报请求），
凭该记录改判。

## 未碰

红级文件、生产服务与数据库、令牌：均未动；未提交 git。
