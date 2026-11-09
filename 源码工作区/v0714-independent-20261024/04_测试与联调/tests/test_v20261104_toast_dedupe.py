"""右下角提示降噪：新作业提示按事件去重、后台轮询不弹阻塞对话框（2026-11-04）。

问题（U2）：学生静置时右下角反复弹「已同步 / 已就绪」。其中一条确定来源是
`syncTeacherAssignments`：服务端在 `new_assignments` 里反复返回同一批作业时，
30 秒轮询每次都会 `window.confirm(...)`。

这里把「要不要提示」的判断抽成纯函数，用 node 直接跑真实源码验证去重语义，
不依赖浏览器。
"""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

CLIENT_ROOT = Path(__file__).resolve().parents[2] / "03_前端"
APP_JS = CLIENT_ROOT / "web_ui_probe" / "app.js"


def _prompt_helpers() -> str:
    """截出与提示去重有关的真实源码片段。"""
    text = APP_JS.read_text(encoding="utf-8")
    start = text.index("const ASSIGNMENT_PROMPT_KEY")
    end = text.index("async function syncTeacherAssignments")
    return text[start:end]


def _run_node(script: str) -> dict:
    node = shutil.which("node")
    if not node:
        pytest.skip("本机没有 node，无法验证前端提示去重逻辑")
    completed = subprocess.run(
        [node, "-e", script], capture_output=True, text=True, timeout=60
    )
    assert completed.returncode == 0, completed.stderr
    return json.loads(completed.stdout.strip().splitlines()[-1])


def test_repeated_poll_returns_only_unprompted_assignments() -> None:
    """同一批作业被轮询返回三次：只有在第一次被选为「需要提示」。"""
    script = f"""
const store = {{}};
global.localStorage = {{
  getItem: (key) => (key in store ? store[key] : null),
  setItem: (key, value) => {{ store[key] = String(value); }},
}};
{_prompt_helpers()}
const batch = [
  {{path: 'C:/tasks/a.md', title: '作业A', task_version: 2}},
  {{path: 'C:/tasks/a.md', title: '作业A', task_version: 2}},
  {{path: 'C:/tasks/b.md', title: '作业B', task_version: 1}},
];
const first = selectUnpromptedAssignments(batch, loadPromptedAssignments());
rememberPromptedAssignments(first.map(assignmentPromptKey));
const second = selectUnpromptedAssignments(batch, loadPromptedAssignments());
const third = selectUnpromptedAssignments(batch, loadPromptedAssignments());
console.log(JSON.stringify({{
  first: first.map(assignmentPromptKey),
  second: second.length,
  third: third.length,
}}));
"""
    result = _run_node(script)
    assert result["first"] == ["C:/tasks/a.md#2", "C:/tasks/b.md#1"], "同一批里的重复项只能算一条"
    assert result["second"] == 0, "第二轮轮询不能再提示"
    assert result["third"] == 0


def test_new_version_of_same_assignment_is_a_new_event() -> None:
    """同一份作业升到 v3 属于新事件，必须提示一次。"""
    script = f"""
const store = {{}};
global.localStorage = {{
  getItem: (key) => (key in store ? store[key] : null),
  setItem: (key, value) => {{ store[key] = String(value); }},
}};
{_prompt_helpers()}
rememberPromptedAssignments(['C:/tasks/a.md#2']);
const unseen = selectUnpromptedAssignments(
  [{{path: 'C:/tasks/a.md', title: '作业A', task_version: 3}}],
  loadPromptedAssignments()
);
console.log(JSON.stringify({{unseen: unseen.map(assignmentPromptKey)}}));
"""
    assert _run_node(script)["unseen"] == ["C:/tasks/a.md#3"]


def test_storage_failure_does_not_break_sync() -> None:
    """私有模式 / 存储被禁用时，读写都不能抛异常，否则同步会整段失败。"""
    script = f"""
global.localStorage = {{
  getItem: () => {{ throw new Error('storage disabled'); }},
  setItem: () => {{ throw new Error('storage disabled'); }},
}};
{_prompt_helpers()}
const prompted = loadPromptedAssignments();
rememberPromptedAssignments(['x#1']);
const unseen = selectUnpromptedAssignments([{{path: 'x', task_version: 1}}], prompted);
console.log(JSON.stringify({{prompted: prompted.length, unseen: unseen.length}}));
"""
    result = _run_node(script)
    assert result == {"prompted": 0, "unseen": 1}


def test_background_poll_never_calls_blocking_confirm() -> None:
    """静默轮询分支里不能再出现 window.confirm。

    直接读源码做结构性断言：silent 分支必须在 confirm 之前 return。
    """
    text = APP_JS.read_text(encoding="utf-8")
    start = text.index("const unseen = selectUnpromptedAssignments")
    block = text[start:start + 1200]
    silent_index = block.index("if (silent && !allowPrompt)")
    confirm_index = block.index("window.confirm")
    assert silent_index < confirm_index, "silent 分支必须先返回，不能走到 confirm"
    assert "showToast" in block[silent_index:confirm_index], "静默时仍要给出一次可见提示"
