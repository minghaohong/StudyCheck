# R3 主控 REQ 落地证据（SC-04 / SC-24）

> 日期：2026-12-01｜分支：`release/0.13.0`｜执行人：主控
> 用途：记录 R3 两个 agent 只能提 REQ 的红级文件，由主控实际落地的改动与复核结果。

## 1. 落地清单

| REQ 来源 | 落地位置 | 实际改动 |
|---|---|---|
| `docs/evidence/SC-04/client-integration.md` §4 | `03_前端/app_logging.py` | 从廖一涵交接包 `04_新增文件/.../03_前端/app_logging.py` 落库，14,615 B；配套 `tests/test_app_logging.py` 落库 |
| 同上 | `03_前端/desktop_app.py` | 顶部 `import app_logging`；`main()` 首两行 `setup_logging()` + `install_all_hooks()` |
| 同上 | `03_前端/web_desktop_app.py` | 顶部 `import app_logging`；主启动入口在 `startup_storage_check` 前挂日志/异常钩子 |
| REQ-local-telemetry-route | `03_frontend/web_desktop_app.py` | `do_POST()` 在会话鉴权前新增 `/api/telemetry/report` 与 `/api/feedback/submit`；复用 `services.telemetry_sink`，异常静默成功，非法 category 400 |
| `docs/evidence/SC-24/ui-req.md` §5 | `03_前端/web_ui_probe/index.html` | 顶栏新增 `#submitFeedbackButton`；toast 前新增 `#feedbackDialog` 与 8 类 select；`app.js` 后新增 `core/support.js?v=20261120-v016`；hero 新增 `#difficultyBadgeHost` |
| 同上 | `03_前端/web_ui_probe/core/support.js` | 补绑 `#feedbackCancelButtonBottom` 关闭反馈弹窗 |
| 同上 | `03_前端/web_ui_probe/styles.css` | 新增难度徽标、档位说明、反馈状态三态样式 |

## 2. 复核命令与原始输出

工作目录：`源码工作区/v0714-independent-20261024/03_前端`

```text
$ py -3.14 -m py_compile web_desktop_app.py desktop_app.py app_logging.py services/telemetry_sink.py
$ node --check web_ui_probe/app.js
$ node --check web_ui_probe/core/support.js
$ echo INDEX_THESIS=$(grep -c thesis web_ui_probe/index.html)
INDEX_THESIS=61
$ echo WEB_THESIS=$(grep -c thesis web_desktop_app.py)
WEB_THESIS=30
$ echo UI_MARKERS=$(grep -c "submitFeedbackButton\|feedbackDialog\|core/support.js\|difficultyBadgeHost" web_ui_probe/index.html)
UI_MARKERS=5
$ echo BRIDGE_ROUTES=$(grep -c "/api/telemetry/report\|/api/feedback/submit" web_desktop_app.py)
BRIDGE_ROUTES=2
```

`py_compile` 与两次 `node --check` 均无输出，退出码 0。

`app_logging` 配套测试：

```text
$ py -3.14 -m pytest tests/test_app_logging.py -q -p no:cacheprovider --basetemp=tmp/pytest-app-logging
............                                                             [100%]
12 passed in 1.53s
```

## 3. 未闭合项

- 本地桥接端点是“入队即成功”，真实补传依赖后端 URL/令牌配置；未在本轮做外网真发。
- `window.__studycheckTelemetry` 注入桥未实现；当前前端走 `fallback` 本地端点，功能等价，桥对象可作为后续优化。
- GUI 真机冒烟仍属门禁 3，未被本证据替代。
- 2026-12-01 01:59 补口：`#feedbackCancelButtonBottom` 已绑定关闭；`.difficulty-badge`、`.difficulty-desc`、`.feedback-status[data-state]` 已补样式。`node --check web_ui_probe/core/support.js` 通过。
- 2026-12-01 02:20 修订：为通过 PIT-033 版本戳门禁，`index.html` 全部资产戳统一为 `20261120-v016`；本文与 `ui-req.md` 中 `core/support.js` 的引用戳同步改写，不再使用 `20261201-r3`。
