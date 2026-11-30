# SC-13 一键反馈与回传 · 本地桥接证据

> 日期：2026-12-01  
> 分支：`release/0.13.0` @ `5c24583`  
> 结论：**客户端到本地队列已通；本地队列到服务端、教师端到端仍 BLOCKED**。本证据不能替代真实服务端投递与教师后台确认。

## 1. 已实现链路

```text
index.html 反馈弹窗
  → core/support.js 组装契约 §5 字段
  → 优先 window.__studycheckTelemetry.reportFeedback(payload)（未注入时跳过）
  → 本地 POST /api/feedback/submit
  → web_desktop_app.py 调 services.telemetry_sink.report_feedback()
  → 本地 telemetry_pending.json 队列
  → 后续 flush() 按契约 POST /api/feedback/
```

全局 JS 错误链路：

```text
window.onerror / unhandledrejection
  → app.js 构造 log 事件
  → 优先 window.__studycheckTelemetry.reportEvent(event)
  → 本地 POST /api/telemetry/report
  → telemetry_sink.report_event()
  → telemetry_pending.json 队列
```

## 2. 静态证据

```bash
cd 源码工作区/v0714-independent-20261024/03_前端

py -3.14 -m py_compile web_desktop_app.py desktop_app.py app_logging.py services/telemetry_sink.py
node --check web_ui_probe/app.js
node --check web_ui_probe/core/support.js
```

三项均退出码 0。

关键标记：

```text
BRIDGE_ROUTES=2
# /api/telemetry/report
# /api/feedback/submit

UI_MARKERS=5
# submitFeedbackButton / feedbackDialog / core/support.js / difficultyBadgeHost
```

客户端 sink 回归：

```text
py -3.14 -m pytest 03_前端/tests/test_telemetry_sink.py -q
9 passed in 0.99s
```

`app_logging` 回归：

```text
py -3.14 -m pytest tests/test_app_logging.py -q -p no:cacheprovider --basetemp=tmp/pytest-app-logging
12 passed in 1.53s
```

## 3. 仍缺什么

| 缺口 | 为什么不能判 PASS |
|---|---|
| 本地队列 → 服务端 `/api/feedback/` 真实投递 | 需要可用后端 URL、令牌与网络环境；当前只验证入队与客户端测试 |
| 教师后台能看到工单 | 需要教师账号与后台路由真实访问 |
| 学生点击反馈按钮的真实 UI 冒烟 | 需要桌面客户端/WebView 环境，Muse 无 GUI |
| 关闭自动上报开关的真人确认 | 已有零请求测试，但缺真实界面开关验收 |
| 反馈包解压后的真人核对 | 清单已写，仍需第二人复核 |

## 4. 当前判定

- SC-13 第 1/2 条：有代码与测试证据，可局部 PASS。
- SC-13 端到端条目：**BLOCKED**。
- 不能因“本地端点已加”而判整卡 PASS。
