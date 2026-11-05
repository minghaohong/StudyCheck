"""更新包下载的兜底行为：主地址失败必须自动换备用地址。

背景：更新清单里 `download_url` 指向 GitHub Release，`fallback_url` 指向自建
镜像。旧实现只读主地址，一旦某个版本没发 Release 或 GitHub 不可达，客户端就
直接报"下载失败"，即使镜像其实可用。
"""

from __future__ import annotations

import hashlib
import sys
from pathlib import Path

import pytest
from tests._layout import client_root

APP_ROOT = client_root()
sys.path.insert(0, str(APP_ROOT))

from web_desktop import actions  # noqa: E402


PAYLOAD = b"fake-installer-bytes" * 64
SHA = hashlib.sha256(PAYLOAD).hexdigest()


class _FakeResponse:
    def __init__(self, body: bytes) -> None:
        self._body = body
        self.headers = {"Content-Length": str(len(body))}

    def read(self, size: int = -1) -> bytes:
        if not self._body:
            return b""
        chunk, self._body = self._body[:size], self._body[size:]
        return chunk

    def __enter__(self) -> "_FakeResponse":
        return self

    def __exit__(self, *exc: object) -> bool:
        return False


def _install_fake_urlopen(monkeypatch: pytest.MonkeyPatch, failing: tuple[str, ...]) -> list[str]:
    requested: list[str] = []

    def fake_urlopen(request, timeout=None):  # noqa: ANN001, ARG001
        url = getattr(request, "full_url", str(request))
        requested.append(url)
        if any(url.startswith(prefix) for prefix in failing):
            raise OSError("connection refused")
        return _FakeResponse(PAYLOAD)

    monkeypatch.setattr(actions, "_update_urlopen", fake_urlopen)
    return requested


@pytest.fixture()
def user_data(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setattr(actions.path_context, "USER_DATA_DIR", tmp_path)
    return tmp_path


def test_download_falls_back_when_primary_is_unreachable(
    user_data: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    requested = _install_fake_urlopen(monkeypatch, failing=("https://github.com/",))
    result = actions.download_update(
        {
            "download_url": "https://github.com/x/y/releases/download/v1/a.exe",
            "fallback_url": "https://mirror.example.com/updates/a.exe",
            "file_name": "a.exe",
            "sha256": SHA,
        }
    )
    assert result["sha256"] == SHA
    assert result["source_url"] == "https://mirror.example.com/updates/a.exe"
    assert requested == [
        "https://github.com/x/y/releases/download/v1/a.exe",
        "https://mirror.example.com/updates/a.exe",
    ]
    assert (user_data / "updates" / "a.exe").read_bytes() == PAYLOAD


def test_download_uses_primary_when_it_works(
    user_data: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    requested = _install_fake_urlopen(monkeypatch, failing=())
    result = actions.download_update(
        {
            "download_url": "https://github.com/x/y/releases/download/v1/a.exe",
            "fallback_url": "https://mirror.example.com/updates/a.exe",
            "file_name": "a.exe",
            "sha256": SHA,
        }
    )
    assert result["source_url"] == "https://github.com/x/y/releases/download/v1/a.exe"
    assert len(requested) == 1


def test_download_reports_failure_when_all_sources_fail(
    user_data: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _install_fake_urlopen(monkeypatch, failing=("https://",))
    with pytest.raises(ValueError, match="更新包下载失败"):
        actions.download_update(
            {
                "download_url": "https://github.com/x/y/a.exe",
                "fallback_url": "https://mirror.example.com/a.exe",
                "file_name": "a.exe",
                "sha256": SHA,
            }
        )
    assert not (user_data / "updates" / "a.exe").exists()
    assert not list((user_data / "updates").glob("*.download"))


def test_download_rejects_hash_mismatch(user_data: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _install_fake_urlopen(monkeypatch, failing=())
    with pytest.raises(ValueError, match="更新包下载失败|校验失败"):
        actions.download_update(
            {
                "download_url": "https://mirror.example.com/a.exe",
                "file_name": "a.exe",
                "sha256": "0" * 64,
            }
        )
    assert not (user_data / "updates" / "a.exe").exists()


def test_download_requires_a_valid_hash(user_data: Path) -> None:
    with pytest.raises(ValueError, match="SHA-256"):
        actions.download_update(
            {"download_url": "https://mirror.example.com/a.exe", "file_name": "a.exe", "sha256": "abc"}
        )
