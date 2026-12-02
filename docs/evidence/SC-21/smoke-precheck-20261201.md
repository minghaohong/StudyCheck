# SC-21 冒烟前置预检（无 GUI）

- 时间：2026-12-01T04:46:08
- 候选版本：0.13.0
- 结论：**BLOCKED**

## 运行记录

- 命令：`C:\Users\hong2\AppData\Local\Programs\Python\Python314\python.exe 源码工作区/v0714-independent-20261024/tools/verify/smoke_precheck.py --version 0.13.0 --out docs/evidence/SC-21`
- 退出码：1
- 耗时：3.69 s

## 检查结果

| 检查 | 状态 | 说明 |
|---|---|---|
| 冒烟清单 docs/smoke_checklist.md | PASS | exists=True, size=8657 |
| 发版门禁 docs/release_gate.md | PASS | exists=True, size=3609 |
| 干净机 bootstrap | PASS | exists=True, size=6950 |
| 依赖锁 requirements-lock.txt | PASS | exists=True, size=3005 |
| 冒烟清单 11 步完整 | PASS | missing=[] |
| 冒烟清单每步字段完整（目的/前置条件/操作/期望/证据/失败看/判定） | PASS | missing={} |
| 发版门禁 P0 清单结构 | PASS | 需要包含 8 条发版门禁与 P0 快速否决项 |
| 版本一致（候选版本 / VERSION / update_manifest.json） | BLOCKED | candidate=0.13.0; 03_前端/VERSION=0.12.1; update_manifest.json version=0.12.1；三处不一致——发版前需先打版本戳 |
| 桌面 UI 端口探活 127.0.0.1:8765 | PASS | FREE（netstat 无监听，端口空闲，客户端未运行——属预期，未启动程序；TCP 直连超时（本机回环疑似被拦截，仅作观测）） |
| 客户端必需依赖可导入（requests / imageio_ffmpeg） | PASS | {"cmd": "C:\\Users\\hong2\\AppData\\Local\\Programs\\Python\\Python314\\python.exe -c import requests, imageio_ffmpeg; print('deps-ok')", "cwd": "D:\\Dev\\StudyCheck\\源码工作区\\v0714-independent-20261024", "exit_code": 0, "duration_s": 0.686, "stdout_tail": "deps-ok", "stderr_tail": ""} |
| 测试命令可用（pytest --version） | PASS | {"cmd": "C:\\Users\\hong2\\AppData\\Local\\Programs\\Python\\Python314\\python.exe -m pytest --version", "cwd": "D:\\Dev\\StudyCheck\\源码工作区\\v0714-independent-20261024", "exit_code": 0, "duration_s": 0.721, "stdout_tail": "pytest 9.2.0", "stderr_tail": ""} |
| 核心入口语法预检 | PASS | [{"path": "D:\\Dev\\StudyCheck\\源码工作区\\v0714-independent-20261024\\03_前端\\web_desktop_app.py", "status": "PASS", "detail": "py_compile OK"}, {"path": "D:\\Dev\\StudyCheck\\源码工作区\\v0714-independent-20261024\\03_前端\\desktop_app.py", "status": "PASS", "detail": "py_compile OK"}, {"path": "D:\\Dev\\StudyCheck\\源码工作区\\v0714-independent-20261024\\03_前端\\app_logging.py", "status": "PASS", "detail": "py_compile OK"}, {"path": "D:\\Dev\\StudyCheck\\源码工作区\\v0714-independent-20261024\\03_前端\\services\\telemetry_sink.py", "status": "PASS", "detail": "py_compile OK"}, {"path": "D:\\Dev\\StudyCheck\\源码工作区\\v0714-independent-20261024\\03_前端\\web_ui_probe\\app.js", "status": "PASS", "detail": "node --check OK"}, {"path": "D:\\Dev\\StudyCheck\\源码工作区\\v0714-independent-20261024\\03_前端\\web_ui_probe\\core\\support.js", "status": "PASS", "detail": "node --check OK"}] |

## 原始输出

```json
{"conclusion": "BLOCKED", "exit_code": 1, "duration_s": 3.69, "json": "D:\\Dev\\StudyCheck\\docs\\evidence\\SC-21\\smoke-precheck-20261201.json", "markdown": "D:\\Dev\\StudyCheck\\docs\\evidence\\SC-21\\smoke-precheck-20261201.md"}
```

## 说明

- 本脚本只做无 GUI 结构性预检；GUI 11 步仍需真机执行，GUI 真跑结论仍为 BLOCKED（本次未执行）。
- 原始 JSON：`D:\Dev\StudyCheck\docs\evidence\SC-21\smoke-precheck-20261201.json`