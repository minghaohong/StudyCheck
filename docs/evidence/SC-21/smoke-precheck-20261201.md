# SC-21 冒烟前置预检（无 GUI）

- 时间：2026-12-01T04:07:24
- 候选版本：0.13.0
- 结论：**PASS**

| 检查 | 状态 | 说明 |
|---|---|---|
| 冒烟清单 docs/smoke_checklist.md | PASS | exists=True, size=6900 |
| 发版门禁 docs/release_gate.md | PASS | exists=True, size=3609 |
| 干净机 bootstrap | PASS | exists=True, size=6950 |
| 依赖锁 requirements-lock.txt | PASS | exists=True, size=3005 |
| 冒烟清单 11 步完整 | PASS | missing=[] |
| 发版门禁 P0 清单结构 | PASS | 需要包含 8 条发版门禁与 P0 快速否决项 |
| 核心入口语法预检 | PASS | [{"path": "D:\\Dev\\StudyCheck\\源码工作区\\v0714-independent-20261024\\03_前端\\web_desktop_app.py", "status": "PASS", "detail": "py_compile OK"}, {"path": "D:\\Dev\\StudyCheck\\源码工作区\\v0714-independent-20261024\\03_前端\\desktop_app.py", "status": "PASS", "detail": "py_compile OK"}, {"path": "D:\\Dev\\StudyCheck\\源码工作区\\v0714-independent-20261024\\03_前端\\app_logging.py", "status": "PASS", "detail": "py_compile OK"}, {"path": "D:\\Dev\\StudyCheck\\源码工作区\\v0714-independent-20261024\\03_前端\\services\\telemetry_sink.py", "status": "PASS", "detail": "py_compile OK"}, {"path": "D:\\Dev\\StudyCheck\\源码工作区\\v0714-independent-20261024\\03_前端\\web_ui_probe\\app.js", "status": "PASS", "detail": "node --check OK"}, {"path": "D:\\Dev\\StudyCheck\\源码工作区\\v0714-independent-20261024\\03_前端\\web_ui_probe\\core\\support.js", "status": "PASS", "detail": "node --check OK"}] |

## 说明

- 本脚本只做无 GUI 结构性预检；GUI 11 步仍需真机执行。
- 原始 JSON：`D:\Dev\StudyCheck\docs\evidence\SC-21\smoke-precheck-20261201.json`