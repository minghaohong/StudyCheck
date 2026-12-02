"""播放链路用例的隔离环境。

来源：这批用例原本是 2026-11-17 播放修复批次（Codex 交付）的验证材料，只随 zip 交付、
没进仓库。2026-11-19 收编进 `tests/playback_suite/`，并接进 `tools/verify/verify_all.py`。

为什么单独一个 conftest：

1. 这批用例会**真起本地 HTTP 播放服务、真写 `watch_log.json`**，所以必须把
   `STUDYCHECK_USER_DATA_DIR` 指到临时目录——否则会写进 `D:\\ToolData\\StudyCheck\\user_data`
   （真人学生数据，禁止读写）。
2. `storage/path_context.py` 在 **import 时**读取该环境变量，因此必须在任何 test 模块
   import 之前设好——conftest 正好在这一刻之前执行。
3. 默认的 `pytest tests` 不收集本目录（见 `../conftest.py` 的 `collect_ignore_glob`），
   由 `verify_all.py` 单独起一轮，避免和其它用例争用同一进程的 `path_context` 缓存。
"""

from __future__ import annotations

import os
import shutil
import sys
import tempfile
from pathlib import Path

FRONTEND = Path(__file__).resolve().parents[2]
if str(FRONTEND) not in sys.path:
    sys.path.insert(0, str(FRONTEND))

_TMP_ROOT = Path(tempfile.mkdtemp(prefix="studycheck-playback-suite-"))
os.environ.setdefault("STUDYCHECK_USER_DATA_DIR", str(_TMP_ROOT / "user_data"))

# 安全闸：如果 path_context 已经被别的用例按默认路径导入过，这里必须炸掉，
# 而不是默默把测试数据写进真实目录。
from storage import path_context  # noqa: E402  （必须在设好环境变量之后）

if _TMP_ROOT.resolve() not in Path(path_context.USER_DATA_DIR).resolve().parents:
    raise RuntimeError(
        "播放链路用例没有拿到隔离的 user_data："
        f"{path_context.USER_DATA_DIR}。请单独跑 `pytest tests/playback_suite`，"
        "或先设置 STUDYCHECK_USER_DATA_DIR 指向临时目录。"
    )


def pytest_sessionfinish(session, exitstatus) -> None:  # noqa: ARG001
    shutil.rmtree(_TMP_ROOT, ignore_errors=True)
