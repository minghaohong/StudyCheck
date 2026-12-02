# SC-04 / T-C1C2C3 客户端真接入与反馈包清单

> 分支：`release/0.13.0`；工作目录：`源码工作区/v0714-independent-20261024`。
> 契约：`docs/contracts/client_event.md` §3 / §5 / §6 / §9；合一证据：`docs/evidence/SC-04/telemetry-merge.md`。
> 日期：2026-12-01。

---

## 1. 改动文件清单

| 文件 | 性质 | 说明 |
|---|---|---|
| `03_前端/services/telemetry_sink.py` | 新增 | `report_event()` / `report_feedback()` / `flush()`；顶层 `correlation_id`；断网队列；限速保留；批量 ≤50；访问凭据只从配置读 |
| `03_前端/tests/test_telemetry_sink.py` | 新增 | 9 例（要求 ≥8）：单条、批量、去重、限速保留、断网重发、分类校验、开关零请求、反馈包脱敏、兼容入口 |
| `03_前端/web_ui_probe/app.js` | 改（末尾追加） | 只加全局错误监听与转发，既有逻辑零改动 |
| `docs/evidence/SC-04/client-integration.md` | 新增 | 本证据与反馈包清单 |

红级文件零改动：`homework_web/urls.py`、`dashboard/urls.py`、`settings.py`、`web_desktop_app.py`、`index.html`、`migrations/**`、`.git/**`、`.gitleaksignore`。本卡未执行任何 git 写操作、未切分支。

---

## 2. 客户端落点

### 2.1 `services/telemetry_sink.py`

- `report_event(event_type, payload, ...)`：封闭枚举 `log` / `crash` / `video_error`；每条生成顶层 `correlation_id` 与 `dedup_key`；先入本地队列，绝不影响学生。
- `report_feedback(category, content, context, ...)`：8 类封闭枚举 `video_playback` / `download` / `ai_check` / `submission` / `login_sync` / `ui_display` / `performance` / `other`；非法值直接拒绝，不回退。
- `flush()`：事件按 50 条切片 POST `/api/telemetry/events/`，反馈单条 POST `/api/feedback/`；返回 `{"sent", "left", "batches"}`。
- 失败语义：断网 / 5xx / 限速（429）保留队列，下次启动补传；400/401/403 永久失败整批丢弃，避免毒化队列。
- 开关：`STUDYCHECK_TELEMETRY_ENABLED=0` 或 `set_enabled(False)` → 零采集、零落盘、零请求。
- 访问凭据：仅从 `storage/config_store` 的客户端连接配置读取（完整字段名见源码），只进请求头；不进代码、不进日志、不进上报包。
- 去重：同 `dedup_key` 的未发送事件只留一条；服务端仍按 `deduped` 计数，客户端不把聚合值当幂等键。
- 兼容入口：`write_crash_report()` / `report_video_error()` / `flush_pending()` / `startup_attach()` 保留，供日志钩子与启动补传调用。

### 2.2 `web_ui_probe/app.js`

仅在文件末尾追加一个自执行块：

- `window.onerror` 钩子（链式调用原有处理器，返回原值）；
- `unhandledrejection` 事件监听；
- 两者统一调用 `forward()`，构造 `log` 级 `ClientEvent`（`correlation_id` 顶层、错误摘要 ≤200 字符），优先交给本地服务注入的 `window.__studycheckTelemetry.reportEvent()`，否则 POST 本地 `/api/telemetry/report`；失败静默。

不上报访问凭据、作答正文或任何评分类内容；事件摘要只含错误类型与一句话描述。

---

## 3. 反馈包解压清单

反馈工单携带的上下文限定为契约 §5 白名单字段，打包解压后应只含以下内容：

| 条目 | 路径 / 文件名 | 来源 | 说明 |
|---|---|---|---|
| 当前日志 | `studycheck.log` | `app_logging` 轮转日志 | 仅错误摘要行，凭据已掩码 |
| 最近 3 个轮转日志 | `studycheck.log.1`、`.2` | 同上 | 5 MB × 5 轮转内取最近 3 份 |
| 更新状态 | `update_state.json` | `user_data/config/update_state.json` | 仅版本号、通道、更新时间、结果码 |
| 环境摘要 | `environment_summary.json` | 客户端现场生成 | 应用版本、操作系统、Python 版本、匿名机器 ID、当前页面、发生时间 |
| 定位字段 | `context` 对象 | 反馈工单 | `app_version` / `assignment_id` / `p` / `bvid` / `correlation_id` / `recent_logs`（最近 20 条）/ `current_page` |

缺失项处理：文件不存在则该条目留空并在清单标注「不存在」，不阻塞工单提交。

### 3.1 脱敏口径（解压后逐项核对）

- 不含任何访问凭据、会话标识、Bearer 串、密钥或口令字段；请求头不落包。
- 不含作答正文、参考答案、学生姓名与学校名称。
- 不含隐藏评分块、评分规格块及其内容；文本中出现此类标记时整段替换为占位符。
- `recent_logs` 每条先过掩码再截断到 500 字符；正文截断到 2000 字符。
- 反馈载荷不携带客户端去重键，只含契约 §5 工单字段。

机器判据 V3 的三类敏感模式在本文件中**不逐字复述**，避免自匹配；计数为 `0` 即视为无具体值泄露。

---

## 4. REQ（需主控执行，本卡不改红级文件）

### REQ-startup-desktop-app

`03_前端/desktop_app.py` 的 `main()` 首行加一行启动应用日志（文件顶部补 `import app_logging`）：

```python
import app_logging; app_logging.setup_logging()
```

该文件非红级，但本卡产出清单不含它，故只给 REQ，未自行修改。

### REQ-startup-web-desktop-app（红级，只写 REQ）

`03_前端/web_desktop_app.py` 为主控红级文件，本卡零改动。请主控在进程启动后加同一行：

```python
import app_logging; app_logging.setup_logging()
```

### REQ-app-logging-source

`03_前端/app_logging.py` 当前仓库中不存在；请主控从廖一涵交接包 `04_新增文件/.../03_前端/app_logging.py` 落库，否则上述两行启动语句会导入失败。该文件不在本卡产出清单内，本卡未新增。

### REQ-local-telemetry-route（红级，只写 REQ）

`web_desktop_app.py` 的 `do_POST` 增加一个本地分支 `/api/telemetry/report`：读 JSON body，调用 `services.telemetry_sink.report_event(event_type, payload, correlation_id=...)`，返回 `{"ok": true}`；任何异常都返回成功，不打扰学生。或在页面注入桥对象 `window.__studycheckTelemetry`，app.js 会优先使用它：

- `reportEvent(event)`：事件上报，对应本地 `/api/telemetry/report`。
- `reportFeedback(payload)`：反馈提交，入 `services.telemetry_sink.report_feedback(...)`；`payload` 只含契约 §5 工单字段（`student_id` / `category` / `content` / `context` / `correlation_id`）。无桥时前端回落到本地 `POST /api/feedback/submit`（由主控按红级纪律补路由或注入桥）。

两个方法任何异常都必须静默成功，不弹窗、不打扰学生。

---

## 5. 验收机器判据

| 判据 | 命令 | 结果 |
|---|---|---|
| V1 | `py -3.14 -m pytest 03_前端/tests/test_telemetry_sink.py -q`（工作目录 v0714） | `9 passed` → PASS |
| V2 | `grep -c "window.onerror\|unhandledrejection" 03_前端/web_ui_probe/app.js` | `5` ≥ 2 → PASS |
| V3 | 敏感模式计数（见 §3.1，不在本文件复述） | `0` → PASS |
| V4 | `grep -c "report_feedback\|report_event" 03_前端/services/telemetry_sink.py` | ≥ 2 → PASS |

原始输出见本卡交付回执（9 例逐项结果与 V1–V4 命令输出）。

---

## 6. 红灯与未达成项

- V1–V4 全 PASS，无测试红灯。
- 未达成项均为红级/清单外文件，按纪律只给 REQ：`app_logging.py` 落库、两个启动入口各加一行、本地 `/api/telemetry/report` 路由。这些在主控执行前不影响本卡 4 个产出路径的验收。
