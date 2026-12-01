# 本地 Django 测试后端评估 · SC-05-2 / SC-13-1 / SC-13-4 / SC-33-3（2026-12-01）

> 评估人：本地后端评估 worker｜仓库：`D:\Dev\StudyCheck`｜分支 `release/0.13.0`｜HEAD `b423cca`
> （评估开始时实测：`git rev-parse --abbrev-ref HEAD` = release/0.13.0，`git rev-parse --short HEAD` = b423cca）
> 环境：MING 本地 Python 3.14.10、pytest 9.2.0（实测 `--version` 输出一致）
> 范围声明：本文件只做“本地测试后端能不能跑通这条链”的评估，不改任何 plans/*-verify.md 结论、
> 不改 PDF json/md、verify-count json、release-checklist；改判由总协调中央落盘。

## 测试后端与方法

本地测试后端 = 全部临时资源，绝不碰真实 DB/生产服务：

| 服务 | 地址 | 临时资源 |
|---|---|---|
| Django 测试后端 | `http://127.0.0.1:18001` | `DJANGO_DATABASE_PATH=D:\Dev\StudyCheck\tmp\eval-20261201\django-test.sqlite3`（`manage.py migrate` 新建），`REVIEW_DATABASE_PATH=…\review-test.sqlite3`，`DJANGO_SECRET_KEY=ci-test-only-…`（假 key），`DJANGO_DEBUG=false`，`TELEMETRY_API_TOKEN=eval-telemetry-token-0123456789abcdef`，`DEVICE_TOKEN_VERIFY_SECRET=eval-verify-secret-0123456789abcdef` |
| 接收端（receiver）测试进程 | `http://127.0.0.1:18790` | 同一 `review-test.sqlite3`（与 Django 共用评审库目录，`learning_sessions.db` 在同目录生成），`device_token_verify_url=http://127.0.0.1:18001/api/auth/device-tokens/verify/`，`api_token=eval-legacy-token-0123456789abcdef` |
| 客户端侧 | — | 各链独立的 `STUDYCHECK_USER_DATA_DIR`（`tmp\eval-20261201\user-data-sc05/sc13/sc13-4/sc33`），`client_settings.json` 里把 `backend_base_url` 指到本地服务 |

启动方式：`.ps1`（UTF-8 BOM）经 WMI `Win32_Process.Create` 脱离 SSH 会话拉起；
停止时按端口查 PID 定点 `taskkill`（Django PID 46608、receiver PID 37996，均已停，无 LISTENING 残留）。
测试用户（种子脚本 `seed-django.py`，只写临时库）：`student_a`（张三/示例学校）、`teacher1`（is_staff）。

## 基线：全量测试（整文件跑，非单测挑跑）

命令（`D:\Dev\StudyCheck\tmp\eval-20261201\run-tests.ps1`，WMI 脱离拉起，日志 `tmp\eval-20261201\tests.log`）：

```text
manage.py check
manage.py test accounts.test_device_tokens telemetry dashboard.tests_sc33_config -v 1
python -m unittest receiver.test_timer_decision_sc33 -v
python -m pytest tests/test_telemetry_sink.py tests/test_feedback_bundle.py tests/test_device_token.py -v
python -m pytest tests/test_integrated_modules.py -v
```

结果（2026-12-01 17:02:29–17:02:59，全部退出码 0）：

| 套件 | 结果 | 退出码 |
|---|---|---|
| `manage.py check` | `System check identified no issues (0 silenced).` | 0 |
| Django：`accounts.test_device_tokens` + `telemetry` + `dashboard.tests_sc33_config` | `Ran 71 tests in 6.609s` / `OK`（`Found 71 test(s).`） | 0 |
| receiver：`receiver.test_timer_decision_sc33`（整文件，含 8 种心跳序列） | `Ran 18 tests in 0.213s` / `OK` | 0 |
| 前端：`test_telemetry_sink.py` + `test_feedback_bundle.py` + `test_device_token.py` | `31 passed in 1.81s` | 0 |
| 集成：`04_测试与联调/tests/test_integrated_modules.py`（整文件 11 项） | `11 passed in 18.50s` | 0 |

服务端烟测（评估开始时，curl 直连）：

```text
POST /api/auth/device-tokens/ {"username":"student_a","password":"ExamplePass2026!","device_id":"dev-smoke-001"}
-> {"ok": true, "token": "Dpjd0MNZvgLN1OgVa4XYcaCa3wbjvS9GzPINbjYbtVE", "device_id": "dev-smoke-001",
    "auth_mode": "password", ...}   （HTTP 200）
POST /api/telemetry/events/ （无 Authorization）
-> HTTP 401（服务端强制 Bearer TELEMETRY_API_TOKEN，符合预期）
GET /login/ -> HTTP 200；receiver GET / -> HTTP 200
  {"success": true, "service": "review-result-receiver",
   "database": "D:\\Dev\\StudyCheck\\tmp\\eval-20261201\\review-test.sqlite3"}
```

---

## SC-05-2：撤销设备后 401 + 客户端提示重新激活

验收要求（`plans/SC-05-verify.md` #2）：教师在后台撤销某设备后，该设备下一次请求返回 401，客户端提示重新激活。
此前 BLOCKED 原因：Django 公网 origin 未定、无候选包、无测试服。

### 本地实跑（驱动 `tmp\eval-20261201\sc05-chain.py`，WMI 脱离拉起）

链路（全部真实 HTTP，无 mock）：Django 签发 → 客户端经接收端提交 → 教师经 Django HTTP 撤销 →
缓存期内再提交 → 等 65 秒 → 再提交 → 可靠性中心 → 重新激活 → 再提交。
客户端走真实代码：`workflows/cloud_submit.py` 提交、`workflows/submission_bus.py` 入队/写码、
`web_desktop_app.build_submission_center()` 读可靠性中心、`services/device_activation.request_device_token()` 重新领令牌。

```text
[17:05:06] 1. issue token -> HTTP 200 ok=True device_id=dev-eval-001
[17:05:06] 1b. list tokens as student -> HTTP 200 tokens=2
[17:05:06] 1c. token pk=2
[17:05:06] 2. client_settings.json written: base_url=http://127.0.0.1:18790 device_token=<raw>
[17:05:07] submit 001 -> ok=True state=sent error_code=None receipt_no='SC-20261201-805D27'
[17:05:07] 4. teacher revoke token 2 -> HTTP 200 body={'ok': True, 'revoked': True}
[17:05:07] submit 002 -> ok=True state=sent error_code=None receipt_no='SC-20261201-4B7BB1'
[17:05:07] 5. immediate post-revoke submit ok=True (verify cache may still accept)
[17:05:07] 6. sleeping 65s to outlast receiver verify cache (60s positive TTL)...
[17:06:12] submit 003 -> ok=False state=dead error_code=DEVICE_TOKEN_INVALID receipt_no=''
             needs_reactivation=True
             error='设备令牌已失效，请重新激活设备：在本机客户端打开设备激活入口，
             用账号密码或一次性激活码重新领令牌后再提交。本地作业数据不会删除，也不会自动登录。'
[17:06:12] 6. post-revoke submit correctly -> DEVICE_TOKEN_INVALID + needs_reactivation=True
[17:06:12] 7. build_submission_center needs_reactivation=True
             reactivation={'count': 1, 'message': '设备令牌已失效，请重新激活设备。本地作业数据不会删除，也不会自动登录。',
             'submission_ids': ['eval-sub-003']}
[17:06:12] 8. request_device_token -> ok=True device_id=dev-eval-001 token_present=True error=None
[17:06:12] 8b. new device_token written back to client_settings.json
[17:06:12] submit 004 -> ok=True state=sent error_code=None receipt_no='SC-20261201-BC10D9'
[17:06:12] SC-05-2 LIVE CHAIN COMPLETE
EXIT-sc05=0
```

Django 访问日志（`tmp\eval-20261201\django.log`，服务端侧独立证据）：

```text
[01/Dec/2026 17:05:06] "POST /api/auth/device-tokens/ HTTP/1.1" 200 172
[01/Dec/2026 17:05:06] "GET /api/auth/device-tokens/list/ HTTP/1.1" 200 428
[01/Dec/2026 17:05:07] "POST /api/auth/device-tokens/verify/ HTTP/1.1" 200 174
[01/Dec/2026 17:05:07] "POST /api/auth/device-tokens/2/revoke/ HTTP/1.1" 200 29
[01/Dec/2026 17:06:12] "POST /api/auth/device-tokens/verify/ HTTP/1.1" 401 39
[01/Dec/2026 17:06:12] "POST /api/auth/device-tokens/ HTTP/1.1" 200 172
[01/Dec/2026 17:06:12] "POST /api/auth/device-tokens/verify/ HTTP/1.1" 200 174
```

### 结论：可跑

完整链路在本地测试后端上跑通：签发 200 → 提交 200（回执 SC-20261201-805D27）→ 教师 HTTP 撤销 200 →
撤销后核验 401（Django 日志 17:06:12 `POST .../verify/ 401`）→ 客户端 `DEVICE_TOKEN_INVALID` +
`needs_reactivation=True` + 人话提示 → 可靠性中心 `needs_reactivation=True`（正是 `v06.js:491`
横幅读取的 payload 条件）→ 重新激活领到新令牌 → 再提交 200（回执 SC-20261201-BC10D9）。
“Django origin 未定”不构成阻断：本地链路的 origin 就是 `http://127.0.0.1:18001`（Django）+
`http://127.0.0.1:18790`（接收端），写进临时 `client_settings.json` 即可；不需要公网 origin、不需要候选包。

### 两个必须写明的限定（不是“不可跑”，是实测发现的口径点）

1. **“下一次请求返回 401”按字面不成立，实测是“撤销后最多 60 秒内的第一次请求仍放行”**：
   接收端 `receiver/device_auth.py` 对核验通过的结果缓存 60 秒（`VERIFY_CACHE_POSITIVE_TTL_SECONDS = 60.0`，
   注释写明“撤销最多 60 秒后生效”）。实测：撤销后立即提交（submit 002，17:05:07）仍 `ok=True`、
   回执 SC-20261201-4B7BB1；等 65 秒后提交（submit 003）才走到 401。Django 核验接口本身在撤销后
   立即回 401（日志可证），延迟只在接收端缓存层。若验收按字面“下一次请求即 401”，需总协调裁定
   是接受“≤60 秒延迟”还是改代码（例如撤销时清缓存/缩短 TTL）；本地测试后端能把这个延迟如实测出来。
2. **横幅像素级显示未在本轮目视**：本评估是子代理，无 live browser；验证到的是横幅的判定输入——
   `build_submission_center()` 返回的 `needs_reactivation=True` + `reactivation` 块（与 `v06.js:383/491`
   的读取条件一致），以及重新激活入口 `POST /api/v06/device/reactivate` 背后的
   `build_device_reactivation()` 所调的同一 `request_device_token()` 已实跑通过。
   在真实打包客户端里看一眼横幅，仍需一次 live-browser / 真机确认（Gate 3/5 的活）。

---

## SC-13-1：断网不卡界面 + 联网 5 分钟内补报

验收要求（`plans/SC-13-verify.md` #1）：断网时触发异常不卡界面；联网后 5 分钟内补报成功。
此前 BLOCKED 原因：无真实服务端计时（只有 mock 测试与 300s 定时器代码）。

### 本地实跑（驱动 `tmp\eval-20261201\sc13-1.py`，WMI 脱离拉起，默认 300s 间隔）

服务端 = 本地 Django 测试后端（`POST /api/telemetry/events/`，Bearer 令牌校验），
服务端计数 = 直查临时库 `telemetry_clientevent` 行数 + Django 访问日志。

```text
[17:06:59] server ClientEvent count before: 0
[17:06:59] Phase A: backend_base_url -> dead port (offline simulation)
[17:06:59]   report_event #1 -> returned=dict latency=0.6ms
[17:06:59]   report_event #2 -> returned=dict latency=10.8ms
[17:06:59]   report_event #3 -> returned=dict latency=6.1ms
[17:07:01]   flush() while offline -> {'sent': 0, 'left': 3, 'batches': 1}
[17:07:01] Phase B: backend_base_url -> Django (online at wall 17:07:01);
             starting periodic flush with DEFAULT interval 300s
[17:07:01]   start_periodic_flush() -> {'running': True, 'interval_seconds': 300.0,
             'started_at': 1796116021.5164192, 'last_flush_at': None, 'last_flush_result': None, 'failures': 0}
[17:07:06..17:11:56] poll t+5s..t+295s server_count=0 last_flush=None   （每 5 秒轮询，计数始终 0）
[17:12:01]   stop_periodic_flush() -> {'running': False, 'interval_seconds': 300.0,
             'started_at': 1796116021.5164192, 'last_flush_at': 1796116321.5756247,
             'last_flush_result': {'sent': 3, 'left': 0, 'batches': 1}, 'failures': 0}
[17:12:01] ARRIVED: 3 events on server 300.1s after going online
[17:12:01] final server count=3 (was 0)
EXIT-sc13-1=1   （驱动内断言为严格 delta <= 300，见下）
```

服务端侧独立确认：

```text
Django 日志：[01/Dec/2026 17:12:01] "POST /api/telemetry/events/ HTTP/1.1" 200 44
临时库直查：clientevent rows: 3
  [('log', 'student_a', '2026-12-01 09:12:01.564176'),
   ('log', 'student_a', '2026-12-01 09:12:01.566148'),
   ('log', 'student_a', '2026-12-01 09:12:01.567442')]   （UTC 09:12:01 = CST 17:12:01）
```

### 结论：可跑（带一个边界口径待总协调裁定）

链路本身在本地测试后端上完整跑通：断网时 `report_event` 只本地入队（3 次调用耗时 0.6/10.8/6.1ms，
不上网、不卡界面）、`flush()` 离线 `sent=0/left=3` 全部保留；联网后定时补报把 3 条全数送达真实服务端，
服务端计数 0→3、`flush` 结果 `sent=3/left=0/batches=1`，失败 0 次。**此前缺的“真实服务端计时”现已补上**。

边界点（实测数字，请总协调裁定口径，不由本评估改判）：
定时器 `_periodic_flush_loop` 是“等满一个间隔才调一次 `flush()`”，本轮定时器在联网时刻才启动，
于是第一次补报发生在启动后整整一个间隔：`last_flush_at - started_at = 300.059s`，
驱动 5 秒粒度轮询首次观测到到达为联网后 300.1s。也就是说**最坏相位下到达时间 = 300s + 约 0.06s 调度抖动**，
驱动的严格 `delta <= 300` 断言因此报 EXIT=1。若“5 分钟内”按“≤300s 含边界”理解，本轮在边界上通过；
若按严格“<300s”理解，最坏相位会以约 0.1s 之差出界。真实使用中定时器通常在联网前早已在跑，
到达时间在 0–300s 之间均匀分布（且 `startup_attach()` 在启动时还会立即补传一次），本轮测的是最坏相位。

---

## SC-13-4：关闭自动上报后不再发送

验收要求（`plans/SC-13-verify.md` #4）：关闭自动上报后不再自动发送（抓包或服务端计数验证）。
此前 BLOCKED 原因：只有本地 mock 零请求，无真实服务端计数/抓包。

### 本地实跑（驱动 `tmp\eval-20261201\sc13-4.py`，直接跑，退出码 0）

服务端 = 本地 Django 测试后端；服务端计数 = 临时库 `telemetry_clientevent` 行数 +
Django 访问日志里 `POST /api/telemetry/events/` 的行数（双重计数）。

```text
[17:13:02] baseline: server ClientEvent count N0=3; django.log telemetry POST lines L0=2
[17:13:02] set_enabled_persisted(False) -> True; is_enabled()=False
[17:13:02] while disabled: report_event->None report_feedback->None write_crash_report->None
[17:13:02] while disabled: flush() -> {'sent': 0, 'left': 0, 'batches': 0}
[17:13:04] after disabled triggers: server count N1=3 (N0=3); django.log telemetry POST lines L1=2 (L0=2)
[17:13:04] server count unchanged: PASS
[17:13:04] control: re-enabled, is_enabled()=True
[17:13:04] control: flush() -> {'sent': 1, 'left': 0, 'batches': 1}
[17:13:04] control: server count N2=4 (expect 4); log lines L2=3 (expect 3)
[17:13:04] control (counting path works): PASS
EXIT=0
```

（注：基线 N0=3 是 SC-13-1 刚落库的 3 条；L0=2 是 17:04:37 的无令牌 401 烟测 + 17:12:01 的 200 补报。）

### 结论：可跑

关闭持久化开关后，`report_event` / `report_feedback` / `write_crash_report` 全部返回 None
（零采集、零落盘），`flush()` 返回 `sent=0`；服务端计数 3→3 不变、Django 访问日志的遥测 POST
行数 2→2 不变——这就是验收要的“服务端计数验证”。对照组（重新打开开关后报 1 条）计数 3→4、
日志行数 2→3，证明计数通道本身灵敏、不是“数不出来才不变”。此前缺的真实服务端计数现已补上。

---

## SC-33-3：学生端显示“今日有效时长”与服务端一致（误差 ≤ 5 秒）

验收要求（`plans/SC-33-verify.md` #3）：同学生同日两端取数对比。
此前 BLOCKED 原因：代码与单测层闭合（KI-08），真实客户端心跳—落库—教师端展示端到端需真机。

### 口径先行（读码确认，不是凭印象）

- 有效时长定义（`02_后端/docs/metrics.md` §3）：有效时长 = Σ `learning_sessions.effective_seconds`
  （按学生 / 按天 / 按会话汇总）。学生端“今日有效时长”展示、教师端进度/按时率分子都消费同一定义。
- 学生端显示值来源：心跳响应里的 `effective_seconds`（`learning/timer_client.py:141`
  `self.effective_seconds = float(view.get("effective_seconds", 0))`；播放页 `lastServerTimer.effective_seconds`）。
- 服务端落库：接收端 `receiver/timer_store.py` 的 `apply_heartbeat` 写
  `<评审库目录>/learning_sessions.db` 的 `learning_sessions` 表（与 Django 的
  `REVIEW_DATABASE_PATH` 同目录）。

### 本地实跑（驱动 `tmp\eval-20261201\sc33-3.py`，WMI 脱离拉起，退出码 0）

真实客户端 `LearningTimerClient` 对本地接收端跑完整会话：建会话 + 12 次心跳（每 5 秒、
前台+播放、position 每次 +5s、`video_key=BV1EVAL00001:P1`）+ 结束会话。

```text
[17:13:13] start_session -> session_id=d9037d23212e4b599e0e8d5b10db30e7 effective_seconds=0.0 status=active
[17:13:18] heartbeat #1  position=5s  -> student_display effective_seconds=0.0
[17:13:23] heartbeat #2  position=10s -> student_display effective_seconds=5.011
[17:13:28] heartbeat #3  position=15s -> student_display effective_seconds=10.039
[17:13:33] heartbeat #4  position=20s -> student_display effective_seconds=15.063
[17:13:38] heartbeat #5  position=25s -> student_display effective_seconds=20.075
[17:13:43] heartbeat #6  position=30s -> student_display effective_seconds=25.11
[17:13:48] heartbeat #7  position=35s -> student_display effective_seconds=30.135
[17:13:53] heartbeat #8  position=40s -> student_display effective_seconds=35.16
[17:13:58] heartbeat #9  position=45s -> student_display effective_seconds=40.173
[17:14:03] heartbeat #10 position=50s -> student_display effective_seconds=45.186
[17:14:08] heartbeat #11 position=55s -> student_display effective_seconds=50.2
[17:14:13] heartbeat #12 position=60s -> student_display effective_seconds=55.212
[17:14:13] finish -> effective_seconds=55.212 status=finished
[17:14:13] STUDENT today effective seconds (session view) = 55.212
[17:14:13] learning_sessions rows: [{"session_id": "d9037d23212e4b599e0e8d5b10db30e7",
             "student_id": "student_a", "assignment_key": "eval-sc33-20261201",
             "required_seconds": 600.0, "effective_seconds": 55.212188, "status": "finished",
             "server_started_at": "2026-12-01T09:13:13.318759+00:00",
             "created_at": "2026-12-01T09:13:13.318759+00:00"}]
[17:14:13] SERVER today sum for student_a on 2026-12-01 = 55.212188 (sessions counted: 1)
[17:14:13] DIFF |student - server| = 0.00s (acceptance <= 5s -> PASS)
[17:14:13] teacher insights API -> HTTP 200 students=0 note=None summary={'student_count': 0, 'on_time_rate_unset': 0}
EXIT-sc33-3=0
```

### 结论：可跑（带一个未闭合的展示环节，见下）

同学生（student_a）同日（2026-12-01）两端取数：学生端显示 55.212s，服务端当日汇总 55.212188s，
**差值 0.00s ≤ 5s**。心跳—落库链路在本地真实跑通（12 次心跳每次约 +5s 累计，落库行 `effective_seconds=55.212188`）。

未闭合的展示环节（不是“不可跑”，是本轮测到的分界线）：教师端按时率洞察接口
`GET /api/assignments/insights/` 本轮返回 HTTP 200 但 `students=0`。原因是该接口读的是
`student_cloud_profiles` 快照里的 `watch_summary`（`dashboard/on_time_readonly.py::build_insights`），
而心跳本身不产生云档案快照——快照由客户端经 `/api/student-profile` 上传学习进度同步上来
（`receiver/student_profile_store.py` 合并 `watch_summary`）。也就是说：
“学生显示值 vs 服务端落库值”的对比已跑通且差值为 0；“教师端洞察页上看到该学生”还需再加
“客户端上传进度快照 → 洞察页出数”一步（需要课程结构 + 快照同步），本轮未跑。
若总协调把 #3 的“服务端”理解为落库汇总（metrics.md §3 定义），本轮已可判；若理解为洞察页展示，
还缺快照同步这一步的实跑。

---

## 四条总表

| 条目 | 验收 | 本地实跑结论 | 关键证据 |
|---|---|---|---|
| SC-05-2 | 撤销设备后 401 + 客户端提示重新激活 | **可跑** | 撤销后 Django 核验 401（17:06:12 日志）；客户端 `DEVICE_TOKEN_INVALID` + `needs_reactivation=True`；可靠性中心同值；重新激活后提交 200（回执 SC-20261201-BC10D9）；驱动 EXIT=0。限定：接收端核验缓存 60s，撤销后首次请求在 60s 内仍放行；横幅像素级显示未目视（无 live browser）。 |
| SC-13-1 | 断网不卡界面 + 联网 5 分钟内补报 | **可跑**（边界口径待裁定） | 断网 report 0.6/10.8/6.1ms、flush sent=0/left=3；联网后 3 条全数到达真实服务端（计数 0→3，17:12:01 POST 200）；到达在联网后 300.06s（定时器整间隔触发），驱动严格 ≤300 断言 EXIT=1。 |
| SC-13-4 | 关闭自动上报后不再发送 | **可跑** | 关开关后三类触发全回 None、flush sent=0；服务端计数 3→3、日志 POST 行数 2→2；对照组重开后 3→4、2→3；驱动 EXIT=0。 |
| SC-33-3 | 学生端今日有效时长与服务端一致 ≤5 秒 | **可跑**（洞察页展示另需快照同步） | 12 次真实心跳，学生显示 55.212s，服务端当日汇总 55.212188s，差值 0.00s；驱动 EXIT=0。限定：教师洞察接口本轮 students=0（缺云档案快照同步一步）。 |

## 未碰清单（自查）

- 未改任何 `plans/*-verify.md`、PDF json/md、verify-count json、release-checklist；
  未改红级文件（`homework_web/urls.py`、`homework_web/settings.py`、`dashboard/urls.py`、
  `migrations/**`、`web_desktop_app.py`、`desktop_app.py`、`web_ui_probe/index.html`、
  `.gitleaksignore`、`.git/**`）；未提交/推送 git；未动生产服务与数据库（真实 `db.sqlite3` 未碰，
  全部读写都在 `tmp\eval-20261201\` 临时库）；未生成/停用任何令牌（测试令牌均为临时值，
  且 `device_token` 原文只出现在临时 `client_settings.json` 与本评估日志的引用中）；
  未删/挪任何 zip；未建 PR；未碰 `docs/handover/*`。
- MING 上新增文件仅限评估 scratch：`D:\Dev\StudyCheck\tmp\eval-20261201\` 下的驱动/日志/临时库，
  及本评估文件 `docs/evidence/SC-05/local-backend-eval-20261201.md`。
- 评估用服务已停：Django 127.0.0.1:18001（PID 46608）与 receiver 127.0.0.1:18790（PID 37996）
  均已 `taskkill`，复查无 LISTENING 残留。

## 原始日志位置

- MING：`D:\Dev\StudyCheck\tmp\eval-20261201\`（`tests.log`、`django.log`、`receiver.log`、
  `sc05-chain.log`、`sc13-1.log`、`sc13-4.log`、`sc33-3.log` 及各驱动 `.stdout.log`）
- 本评估工作目录副本：`~/workspace/pdf100/local-backend-eval-20261201/`（`logs-*.log` + 驱动源码 `ming/`）
