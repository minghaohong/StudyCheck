"""`04_测试与联调/tests` 的全局夹具。

这里只做一件事：**把外部 Codex CLI 关掉**。

原因（2026-11-19 定位）：本机装了 `codex.exe`
（`C:\\Users\\hong2\\AppData\\Local\\OpenAI\\Codex\\bin\\...`），
于是 `workflows/import_md.initialize_course()` 会真的起一个 Codex 子进程，
一直等到 300 秒超时才降级到本地解析。结果同一份代码在两个环境两种表现：

- 开发机（装了 Codex）：`test_v20261104_real_md_import.py`、
  `test_v20261104_episode_question_scope.py` 单文件跑 2~5 分钟，超时被杀；
- 干净机器（没装 Codex）：0.1 秒过。

这不是"慢测试"，是**测试粘在开发机状态上**——用例名写着"走本地降级路径"，
却从来没真正走过降级路径。

需要真 Codex 行为的用例不受影响：它们都在用例内部自己
`monkeypatch.setattr(codex_service, "find_codex_command", ...)` 注入 fake 命令，
而 autouse 夹具先执行、用例内的 setattr 后执行，后者覆盖前者。
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

_TEST_ROOT = Path(__file__).resolve().parent
if str(_TEST_ROOT) not in sys.path:
    sys.path.insert(0, str(_TEST_ROOT))

# 2026-12-01：联调套件单文件/单用例运行时也必须能 import 03_前端 的
# services / workflows / learning 包。此前依赖“先跑 03 套件把路径注入进程”
# 的隐式顺序，一旦只跑 04 的一条例子就会 ModuleNotFoundError。
_CLIENT_ROOT = _TEST_ROOT.parent.parent / "03_前端"
if str(_CLIENT_ROOT) not in sys.path:
    sys.path.insert(0, str(_CLIENT_ROOT))


@pytest.fixture(autouse=True)
def disable_external_codex(monkeypatch: pytest.MonkeyPatch):
    """默认让"找不到 Codex"，强制走本地确定性解析。

    打最底层（`codex_cli_runtime`）而不只是 `codex_service`：后者只是转发，
    而 `learning/self_repair.py` 等模块直接调 `codex_service.find_codex_command()`
    → 再转发到底层，两层都打才不会留缝。
    """
    from services import codex_cli_runtime, codex_service

    monkeypatch.setattr(codex_cli_runtime, "find_codex_command", lambda: None)
    monkeypatch.setattr(codex_service, "find_codex_command", lambda: None)
    yield
