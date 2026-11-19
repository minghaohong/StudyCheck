# -*- coding: utf-8 -*-
"""测试/联调共用的组件路径（Django 侧实现）。

`04_测试与联调/run_tests/project_layout.py` 是联调运行器专用版本；直接在
`02_后端/homework_web` 跑 `manage.py test`（全量回归的常规方式）时它不在
sys.path 上，历史上有两个测试模块因此整模块收集失败：

* `dashboard/tests_v074_server_runtime.py`（v0.7.4 上线验收 9 条）
* `dashboard/tests_assignment_delivery.py`（真 LiveServer + 桌面客户端的联调）

模块导入失败在 `manage.py test` 里只体现成一行 `_FailedTest`，很容易被当成噪声
略过——等于整组验收被静默跳过。这里给 Django 侧一个等价实现，两条入口都能跑。
"""
from __future__ import annotations

from pathlib import Path

BACKEND_ROOT = Path(__file__).resolve().parent          # 02_后端/homework_web
REPO_ROOT = BACKEND_ROOT.parents[1]                     # v0714-independent-20261024
_SOURCE_ROOT = REPO_ROOT / "源码工作区"


def client_source_dir() -> Path:
    """返回桌面客户端源码目录（`.../03_前端`）。"""
    candidate = REPO_ROOT / "03_前端"
    if not candidate.exists():
        raise FileNotFoundError(f"找不到客户端源码目录：{candidate}")
    return candidate


def backend_source_dir() -> Path:
    """返回后端源码目录（`.../02_后端`）。"""
    return REPO_ROOT / "02_后端"
