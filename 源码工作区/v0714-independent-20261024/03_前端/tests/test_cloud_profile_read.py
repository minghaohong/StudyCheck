"""云端档案分块读取回归（2026-11-20 现场 P0）。

现场：某账号云端快照 20MB，链路 ~22KB/s，一次性 response.read() 配 15s
socket 超时，读到一半就 TimeoutError → 被误报成「暂时无法连接云端」。

守三点：
1. 分块读能把完整响应拼回来（不改变正常档案行为）；
2. 总预算耗尽抛 CloudProfileReadTimeout（对症文案），不是通用「无法连接」；
3. 该异常带已读字节数，方便学生/管理员判断档案多大。
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from workflows import cloud_profile  # noqa: E402


class _FakeResponse:
    """按固定块返回数据的假响应，可控制在第几块后停止。"""

    def __init__(self, chunks: list[bytes], delay: float = 0.0) -> None:
        self._chunks = chunks
        self._index = 0
        self._delay = delay

    def read(self, size: int) -> bytes:
        if self._index >= len(self._chunks):
            return b""
        chunk = self._chunks[self._index]
        self._index += 1
        if self._delay:
            import time

            time.sleep(self._delay)
        return chunk


def test_chunked_read_reassembles_full_response(monkeypatch):
    payload = b'{"ok": true, "data": "' + (b"x" * 5000) + b'"}'
    chunks = [payload[i : i + 64] for i in range(0, len(payload), 64)]
    monkeypatch.setattr(cloud_profile, "READ_CHUNK_BYTES", 64)

    result = cloud_profile._read_response_bounded(_FakeResponse(chunks))

    assert result == payload


def test_chunked_read_respects_reader_chunk_size(monkeypatch):
    """每次 read 必须按 READ_CHUNK_BYTES 请求，不能一次性读全部。"""
    monkeypatch.setattr(cloud_profile, "READ_CHUNK_BYTES", 8)
    response = _FakeResponse([b"12345678", b"abcdefgh"])
    calls: list[int] = []

    class Spy(_FakeResponse):
        def read(self, size: int) -> bytes:
            calls.append(size)
            return super().read(size)

    cloud_profile._read_response_bounded(Spy([b"12345678", b"abcdefgh"]))
    assert calls and all(c == 8 for c in calls), calls


def test_total_timeout_raises_diagnostic_not_generic_connection(monkeypatch):
    """总预算耗尽 → CloudProfileReadTimeout，文案对症，不含「无法连接」。"""
    monkeypatch.setattr(cloud_profile, "READ_CHUNK_BYTES", 8)
    # 预算极小，读一块就超时
    monkeypatch.setattr(cloud_profile, "READ_TOTAL_TIMEOUT_SECONDS", 0.001)
    response = _FakeResponse([b"12345678", b"abcdefgh"], delay=0.01)

    with pytest.raises(cloud_profile.CloudProfileReadTimeout) as excinfo:
        cloud_profile._read_response_bounded(response)

    message = str(excinfo.value)
    assert "无法连接" not in message, "档案大不是断网，别再说无法连接"
    assert "修复权限" not in message, "更不是写盘失败"
    assert "KB" in message and "档案" in message, message


def test_read_timeout_carries_bytes_read(monkeypatch):
    monkeypatch.setattr(cloud_profile, "READ_CHUNK_BYTES", 4)
    monkeypatch.setattr(cloud_profile, "READ_TOTAL_TIMEOUT_SECONDS", 0.001)
    response = _FakeResponse([b"abcd", b"efgh", b"ijkl"], delay=0.01)

    with pytest.raises(cloud_profile.CloudProfileReadTimeout) as excinfo:
        cloud_profile._read_response_bounded(response)

    assert excinfo.value.bytes_read >= 4, "要告诉学生已读多少，便于判断档案多大"


def test_empty_response_returns_empty_bytes(monkeypatch):
    monkeypatch.setattr(cloud_profile, "READ_CHUNK_BYTES", 8)
    assert cloud_profile._read_response_bounded(_FakeResponse([])) == b""
