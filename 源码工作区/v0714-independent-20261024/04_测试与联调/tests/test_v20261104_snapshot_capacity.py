"""快照请求容量统一（2026-11-04，清单 A3）。

原来 HTTP 层写死 3 MB，而快照校验用 `MAX_SNAPSHOT_BYTES`（默认 20 MB）。
学生进度一旦接近 3 MB，先被 HTTP 层拒掉，返回的还是笼统的「内容大小无效」。
现在两边引用同一个常量，且错误信息带上实际上限。
"""

from __future__ import annotations

import sys
from pathlib import Path

RECEIVER = Path(__file__).resolve().parents[2] / "02_后端" / "receiver"
if str(RECEIVER) not in sys.path:
    sys.path.insert(0, str(RECEIVER))

from student_profile_store import MAX_REQUEST_BYTES, MAX_SNAPSHOT_BYTES  # noqa: E402


def test_request_limit_is_snapshot_limit_plus_wrapper_overhead() -> None:
    assert MAX_REQUEST_BYTES == MAX_SNAPSHOT_BYTES + 1024 * 1024
    assert MAX_REQUEST_BYTES > MAX_SNAPSHOT_BYTES


def test_both_servers_use_the_shared_constant() -> None:
    for name in ("receiver_server.py", "receiver_server_current.py"):
        source = (RECEIVER / name).read_text(encoding="utf-8")
        assert "3 * 1024 * 1024" not in source, f"{name} 仍在写死 3 MB"
        assert "length > MAX_REQUEST_BYTES" in source, f"{name} 未引用统一上限"
        assert "MAX_REQUEST_BYTES // (1024 * 1024)" in source, "超限提示必须写清上限是多少 MB"
