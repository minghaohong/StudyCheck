# SC-04-2 本地后端 curl -i 三负例原始输出（2026-12-01）

> 执行人：SC-04-2 本地 curl worker｜分支 `release/0.13.0`｜HEAD `b423cca`
> 时间：2026-12-01 21:00:33–21:00:35（本地时间，GMT+8；响应头 Date 为 GMT 13:00:xx）
> 范围声明：**本文件只留本地测试后端的准备性原始输出，不改任何 `plans/*-verify.md` 结论，
> 不改判。SC-04-2 仍为 BLOCKED**——验收级证据须等廖一涵 L3 合入 → 测试服安装 + 冻结解除 →
> 对真实接口跑 `curl -i`（见 §7）。

## 1. 三负例是什么（以 `plans/SC-04-verify.md` #2 为准，路由按仓库实际）

| 负例 | 验收原文 | 实际打的接口 | 判定依据 |
|---|---|---|---|
| 401 | 未带令牌返回 401 | `POST /api/telemetry/events/`，不带 `Authorization` 头 | `telemetry/views.py:47` 注释"必须带令牌——无令牌 401"、`:64 JsonResponse 401` |
| 429 | 超过频率限制返回 429 | 同一 `machine_id` 1 小时内第 31 条事件（上限 30 条/小时/机，旧三类桶） | `telemetry/views.py:155` 注释、`:164 status=429`；`telemetry/tests.py:130 test_rate_limit_31st_event_per_machine_429` |
| 413 | 上传超过 5MB 返回 413 | `POST /api/telemetry/log-packages/`，multipart `file` 字段，文件 5,242,881 字节（上限 5,242,880） | `telemetry/views.py:302 status=413`；`telemetry/tests.py:188 test_upload_over_5mb_413` |

口径说明：plan #2 操作栏写的是旧称 `POST /api/client-errors/`，仓库实际路由是
`POST /api/telemetry/events/`（事件）与 `POST /api/telemetry/log-packages/`（日志包上传），
与 `docs/evidence/SC-04/sc04-2-blocked-verify-20261201.md` §2 附注一致，本轮按实际路由打。
事件体沿用单测形状（`telemetry/tests.py` `_crash_event`）：`event_type=crash`、
`machine_id` / `student_id=S-1` / `app_version=0.12.1`、traceback payload、`dedup_key` 逐条唯一。

## 2. 本地测试后端（沿用 SC-05 评估模式，全部临时资源，绝不碰生产）

| 项 | 值 |
|---|---|
| Django 测试后端 | `http://127.0.0.1:18001`（`manage.py runserver 127.0.0.1:18001 --noreload`） |
| 临时库 | `D:\Dev\StudyCheck\tmp\eval-sc0402-20261201\django-test.sqlite3`（`migrate` 新建，EXIT-migrate=0） |
| 评审库 | 同目录 `review-test.sqlite3` |
| 假密钥 | `DJANGO_SECRET_KEY=ci-test-only-dummy-secret-key-not-for-production-…`（与 SC-05 评估同值） |
| 其他环境 | `DJANGO_DEBUG=false`；`TELEMETRY_API_TOKEN=eval-telemetry-token-0123456789abcdef`（测试专用假令牌，与 SC-05 评估同值）；`DEVICE_TOKEN_VERIFY_SECRET=eval-verify-secret-…`；`TELEMETRY_LOG_PACKAGES_DIR=<eval 目录>\telemetry-packages` |
| curl | `curl.exe 8.22.0 (Windows)` |
| Python | `D:\Dev\StudyCheck\.venv-studycheck\Scripts\python.exe` 3.14.10 |
| 启动方式 | `.ps1`（UTF-8 BOM）经 WMI `Win32_Process.Create` 脱离 SSH 会话拉起；停止时杀 python 父进程（连带子进程），复查端口无 LISTENING 残留 |

本次有效运行为第三轮（见 §6 过程记录）：Django 启动器 powershell PID 62396，
python 父进程 PID 53816、runserver 子进程 PID 8124（唯一 LISTENING）；curl 驱动启动器 PID 58984。
服务已停：18001 无 LISTENING 残留。

## 3. 对照组（先跑，证明令牌与服务本身是通的）

命令原文：

```text
curl.exe -i -X POST -H "Content-Type: application/json" -H "Authorization: Bearer eval-telemetry-token-0123456789abcdef" --data-binary @D:\Dev\StudyCheck\tmp\eval-sc0402-20261201\body-control.json http://127.0.0.1:18001/api/telemetry/events/
```

请求体（`body-control.json`）：`{"events": [{"event_type": "crash", "machine_id": "sc0402-control", "student_id": "S-1", "app_version": "0.12.1", "payload": {"traceback": "Traceback (most recent call last):\n  File \"D:\\app\\main.py\", line 42, in run\n    1/0\nZeroDivisionError: division by zero"}, "dedup_key": "control-1"}]}`

完整原始输出（`CURL_EXIT_CODE: 0`）：

```text
HTTP/1.1 200 OK
Date: Tue, 01 Dec 2026 13:00:34 GMT
Server: WSGIServer/0.2 CPython/3.14.10
Content-Type: application/json
X-Frame-Options: DENY
Content-Length: 44
X-Content-Type-Options: nosniff
Referrer-Policy: same-origin
Cross-Origin-Opener-Policy: same-origin

{"accepted": 1, "deduped": 0, "received": 1}
```

## 4. 三负例完整原始输出

注：每条 `curl -i` 的 stderr 只有 curl 自身进度表（`% Total ... Speed` 几行），无其他内容，
故下文只贴 stdout（响应头 + 体）；完整 stdout + stderr 见原始日志 `sc0402-curl.log`。
curl 退出码均为 0（未加 `--fail`，HTTP 错误状态不影响 curl 退出码，属预期）。

### 4.1 负例 401——未带令牌（2026-12-01 21:00:34）

命令原文（与对照组同一请求体形状，`machine_id=sc0402-401`、`dedup_key=neg401-1`，**不带 Authorization 头**）：

```text
curl.exe -i -X POST -H "Content-Type: application/json" --data-binary @D:\Dev\StudyCheck\tmp\eval-sc0402-20261201\body-401.json http://127.0.0.1:18001/api/telemetry/events/
```

完整原始输出（`CURL_EXIT_CODE: 0`）：

```text
HTTP/1.1 401 Unauthorized
Date: Tue, 01 Dec 2026 13:00:34 GMT
Server: WSGIServer/0.2 CPython/3.14.10
Content-Type: application/json
X-Frame-Options: DENY
Content-Length: 25
X-Content-Type-Options: nosniff
Referrer-Policy: same-origin
Cross-Origin-Opener-Policy: same-origin

{"error": "unauthorized"}
```

### 4.2 负例 429——同一机器第 31 条事件（2026-12-01 21:00:34–21:00:35）

铺垫：同一 `machine_id=sc0402-rl-machine`、`dedup_key=rl-0`…`rl-29`，逐条 POST，共 30 条，
每条 `curl_exit=0 http=200`（逐条完整原始输出见 `setup-429-raw.txt`，30 个 `HTTP/1.1 200 OK`，
体均为 `{"accepted": 1, "deduped": 0, "received": 1}`；首条示例见 §5）。

第 31 条命令原文（`dedup_key=rl-30`，其余同铺垫）：

```text
curl.exe -i -X POST -H "Content-Type: application/json" -H "Authorization: Bearer eval-telemetry-token-0123456789abcdef" --data-binary @D:\Dev\StudyCheck\tmp\eval-sc0402-20261201\body-429-31.json http://127.0.0.1:18001/api/telemetry/events/
```

第 31 条请求体（`body-429-31.json`，原文照录）：

```text
{"events": [{"event_type": "crash", "machine_id": "sc0402-rl-machine", "student_id": "S-1", "app_version": "0.12.1", "payload": {"traceback": "Traceback (most recent call last):\n  File \"D:\\app\\main.py\", line 42, in run\n    1/0\nZeroDivisionError: division by zero"}, "dedup_key": "rl-30"}]}
```

第 31 条完整原始输出（`CURL_EXIT_CODE: 0`）：

```text
HTTP/1.1 429 Too Many Requests
Date: Tue, 01 Dec 2026 13:00:35 GMT
Server: WSGIServer/0.2 CPython/3.14.10
Content-Type: application/json
X-Frame-Options: DENY
Content-Length: 54
X-Content-Type-Options: nosniff
Referrer-Policy: same-origin
Cross-Origin-Opener-Policy: same-origin

{"error": "rate_limited", "limit": 30, "window": "1h"}
```

### 4.3 负例 413——上传超过 5MB（2026-12-01 21:00:35）

输入文件：`D:\Dev\StudyCheck\tmp\eval-sc0402-20261201\big-log.zip`，`size=5242881` 字节
（5×1024×1024+1，上限 5242880），内容为 `b"x"` 重复填充（服务端只按大小判定，不验 zip 内容，
与单测 `test_upload_over_5mb_413` 同做法）。

命令原文：

```text
curl.exe -i -X POST -H "Authorization: Bearer eval-telemetry-token-0123456789abcdef" -F "file=@D:\Dev\StudyCheck\tmp\eval-sc0402-20261201\big-log.zip;filename=log.zip" http://127.0.0.1:18001/api/telemetry/log-packages/
```

完整原始输出（`CURL_EXIT_CODE: 0`；注意 multipart 上传时 curl 先收到一个中间态
`HTTP/1.1 100 Continue`，最终状态是第二行 `413`，判定取最后一个状态行）：

```text
HTTP/1.1 100 Continue

HTTP/1.1 413 Content Too Large
Date: Tue, 01 Dec 2026 13:00:35 GMT
Server: WSGIServer/0.2 CPython/3.14.10
Content-Type: application/json
X-Frame-Options: DENY
Content-Length: 73
X-Content-Type-Options: nosniff
Referrer-Policy: same-origin
Cross-Origin-Opener-Policy: same-origin

{"error": "package_too_large", "max_bytes": 5242880, "received": 5242881}
```

## 5. 汇总与服务端侧独立印证

驱动汇总（`sc0402-curl.log` 末尾，`EXIT-sc0402=0`）：

```text
SUMMARY 2026-12-01 21:00:35
control 200: curl_exit=0 http=200
neg401  401: curl_exit=0 http=401
neg429 setup 30x200: OK
neg429  429: curl_exit=0 http=429
neg413  413: curl_exit=0 http=413 file_bytes=5242881
ALL THREE NEGATIVES AS EXPECTED: True
EXIT-sc0402=0
```

Django 访问日志（`django-sc0402.log`，服务端侧独立计数，与驱动逐条对得上，
遥测 POST 共 34 条，无多余请求）：

```text
POST /api/telemetry/events/      200 × 31（对照组 1 + 429 铺垫 30）
POST /api/telemetry/events/      401 × 1
POST /api/telemetry/events/      429 × 1
POST /api/telemetry/log-packages/ 413 × 1
```

（另有 4 次 `GET /login/ 200`，其中 1 次是驱动等服探针 21:00:34；其余 3 次在 21:00:34–59 间，
来源未确认——只读探针，不碰遥测表，遥测 POST 计数与驱动完全一致，故不影响本证据。
如需追查，可查 MING 上同时段在跑的其他探针。）

## 6. 过程记录（为什么有效运行是第三轮）

1. **第一轮（20:49–20:51）：四项输出本身全对，但 413 判定误报。**
   `.ps1` 初版无 UTF-8 BOM，`Set-Location` 中文路径被按 GBK 解码失败，
   migrate/runserver 均因找不到 `manage.py` 退出；补 BOM 后重跑，401/429 全对，
   413 服务端实回 `413 Content Too Large`，但驱动取了第一个状态行
   `HTTP/1.1 100 Continue`，汇总误判 `MISMATCH`、`EXIT-sc0402=1`。
   教训与 AGENTS.md 一致：`.ps1` 必须存 UTF-8 BOM；`curl -i` 有 `100 Continue` 中间态时，
   判定必须取最后一个状态行。
2. **第二轮（20:53–20:54）：被陈旧服务端污染，作废。**
   停旧 Django 时只杀了 WMI 启动器 powershell（PID 64300），其 python 子进程（runserver）
   孤儿存活，并继续监听 18001；新旧两个 runserver 共用同一端口（最先绑定的收请求），
   第二轮 curl 全打到第一轮的旧服务上——旧库已有 30 条 `sc0402-rl-machine` 事件，
   429 铺垫 30 条开局即 429。发现后将三个残留 python runserver 全部杀掉
   （当时 PIDs 57536/33784/8896，含 SC-05 评估遗留的一台），复查 18001 无 LISTENING，
   再清库重跑。教训：停 Django 必须杀 python 父进程（连带子进程），只杀启动器不够；
   runserver 父子进程成对出现（父为重载监控、子为实际服务），属正常形态。
3. **第三轮（21:00:33–21:00:35）：干净单服务，全绿。**
   重启前复查：18001 唯一 LISTENING（子进程 PID 8124），`migrate` 单次、`EXIT-migrate=0`；
   本文件 §3–§5 即第三轮原始输出。跑完已停服，18001 无 LISTENING 残留。

## 7. 还缺什么（卡点不变）

- 本证据是**本地测试后端**（`127.0.0.1:18001`、临时库、假令牌）上的准备性输出，
  **不是验收级证据**，SC-04-2 仍为 BLOCKED，不改判。
- 解锁仍须：廖一涵 L3 客户端联调合入 → 测试服安装 + 冻结解除 → 对**真实接口**跑
  `curl -i` 三负例（401/429/413）并留原始输出。届时 401 腿要走真实链路
  （无令牌调真实 `/api/telemetry/events/`），429 腿按同一机器 30+1 打，413 腿按 >5MB 包打。

## 8. 未碰清单（自查）

- 未改任何 `plans/*-verify.md`、PDF json/md、verify-count json、release-checklist；
  未改红级文件；未提交/推送 git（HEAD 仍 `b423cca`，工作区未动本卡以外内容）；
  未动生产服务与数据库（真实 `db.sqlite3` 未碰，全部读写都在
  `tmp\eval-sc0402-20261201\` 临时库）；未生成/停用任何令牌
  （所用 `TELEMETRY_API_TOKEN` 为测试专用假值，与 SC-05 评估同值）；
  未碰 `docs/handover/*`。
- MING 上新增文件仅限本卡 scratch：`D:\Dev\StudyCheck\tmp\eval-sc0402-20261201\` 下的
  驱动/日志/临时库，及本证据文件 `docs/evidence/SC-04/local-backend-curl-negatives-20261201.md`。
- 评估用服务已停：Django `127.0.0.1:18001`（父进程 PID 53816 已杀，子进程随之退出），
  复查无 LISTENING 残留。另：停服复查时看到一个无关 python 进程
  （PID 33044，跑 `tmp\eval-20261201\sc13-1-normal.py`，SC-05 评估遗留），未动它。

## 9. 原始日志位置

- MING：`D:\Dev\StudyCheck\tmp\eval-sc0402-20261201\`
  （`sc0402-curl.log`、`setup-429-raw.txt`、`django-sc0402.log`、
  `sc0402-curl.py`、`run-django-sc0402.ps1`、`run-sc0402-curl.ps1`、
  `body-control.json`、`body-401.json`、`body-429-*.json`、`big-log.zip`、
  `django-test.sqlite3`、`review-test.sqlite3`）
- 本证据工作目录副本：`~/workspace/sc0402/`（同名日志 + 驱动源码）
