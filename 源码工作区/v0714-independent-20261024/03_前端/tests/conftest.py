"""`03_前端/tests` 的收集规则。

`playback_suite/` 里的用例会真起本地播放服务、真写 `watch_log`，并且要求
`STUDYCHECK_USER_DATA_DIR` 在任何模块 import 之前就指向临时目录（见该目录的 conftest）。
混在默认这一轮里跑，会因为 `storage.path_context` 已被别的用例按默认路径导入而拿不到
隔离目录，所以默认**不收集**它，改由 `tools/verify/verify_all.py` 单独起一轮：

    pytest tests                      # 常规用例（不含 playback_suite）
    pytest tests/playback_suite       # 播放链路：9 业务 + 21 JS + 1 控件

判定方式：看本次调用的目标路径里有没有 `playback_suite`——显式点名才收集。
"""

from __future__ import annotations

import sys
from pathlib import Path

_HERE = Path(__file__).resolve().parent
_EXPLICIT = any("playback_suite" in str(Path(arg).as_posix()) for arg in sys.argv[1:])

collect_ignore_glob = [] if _EXPLICIT else ["playback_suite/*"]
