"""操作失败时的错误码与可复制诊断（2026-11-04）。

现状问题：保存作业/自查失败只弹一句中文，学生说不清、老师查不到，
最后只能让学生「再试一次」。这里验证：
- 请求封装把错误码、HTTP 状态、请求路径带在 Error 上；
- 诊断文本包含错误码、学生、课程、最近同步时间、版本；
- 保存与自查两处失败都会走这个对话框。
"""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

CLIENT_ROOT = Path(__file__).resolve().parents[2] / "03_前端"
APP_JS = CLIENT_ROOT / "web_ui_probe" / "app.js"
STYLES = CLIENT_ROOT / "web_ui_probe" / "styles.css"


def _diagnostic_function() -> str:
    text = APP_JS.read_text(encoding="utf-8")
    start = text.index("function buildDiagnosticText")
    end = text.index("async function showActionError")
    return text[start:end]


def test_api_error_carries_code_status_and_path() -> None:
    text = APP_JS.read_text(encoding="utf-8")
    assert "failure.code =" in text
    assert "failure.status = response.status" in text
    assert "failure.path = path" in text


def test_failure_dialogs_are_wired_for_save_and_self_check() -> None:
    text = APP_JS.read_text(encoding="utf-8")
    assert "showActionError('作业没有保存成功'" in text
    assert "showActionError('自查没有启动成功'" in text


def test_diagnostic_text_contains_what_a_teacher_needs() -> None:
    node = shutil.which("node")
    if not node:
        pytest.skip("本机没有 node，无法执行前端诊断函数")
    script = f"""
let currentData = {{
  profile: {{student_name: '张三', school_name: '示例学校'}},
  course: {{title: '电路基础', markdown_path: 'C:/courses/电路基础.md'}},
  app: {{version: '0.9.14'}},
}};
const document = {{querySelector: () => ({{textContent: '最近同步 12:30'}})}};
{_diagnostic_function()}
const failure = new Error('云端档案正在被其他设备写入');
failure.code = 'PROFILE_BUSY';
failure.status = 400;
failure.path = '/api/homework';
console.log(JSON.stringify({{text: buildDiagnosticText(failure, '保存作业')}}));
"""
    # node 输出是 UTF-8 中文；本机控制台默认 GBK 时，不指定编码会让
    # 读取线程解码失败、stdout 变 None，必须显式用 UTF-8 接。
    completed = subprocess.run([node, "-e", script], capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert completed.returncode == 0, completed.stderr
    report = json.loads(completed.stdout.strip().splitlines()[-1])["text"]

    for expected in ("PROFILE_BUSY", "保存作业", "张三", "示例学校", "电路基础",
                     "最近同步 12:30", "0.9.14", "/api/homework"):
        assert expected in report, f"诊断缺少：{expected}"


def test_diagnostic_box_has_styling() -> None:
    assert ".diagnostic-text" in STYLES.read_text(encoding="utf-8")
