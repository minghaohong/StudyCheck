"""B 站下载失败分类：把「网络出口」和「视频本身」分开（2026-11-04）。

用户反馈 V3：「B 站视频下载不了，打开梯子规则模式后解决」。这说明至少那一例
是网络出口/代理问题，不能笼统归成「链接失效」。这里验证分类函数能把
DNS / 超时 / 连接重置 / 证书 / 403 / 412 / 格式 / 登录 / 404 分开，
并在文案里如实给出当前系统代理状态（只读，不修改设置）。
"""

from __future__ import annotations

import sys

import pytest

from tests._layout import client_root

CLIENT_ROOT = client_root()
if str(CLIENT_ROOT) not in sys.path:
    sys.path.insert(0, str(CLIENT_ROOT))

from services import video_service  # noqa: E402

BILI = "https://www.bilibili.com/video/BV1xx411c7mD"


def _classify(error: str) -> dict:
    return video_service.normalize_video_download_error(BILI, error)


@pytest.mark.parametrize(
    "error, expected",
    [
        ("ERROR: [Errno 11001] getaddrinfo failed", "BILIBILI_NETWORK_DNS"),
        ("ERROR: Unable to download webpage: <urlopen error [Errno -3] Temporary failure in name resolution>",
         "BILIBILI_NETWORK_DNS"),
        ("ERROR: Read timed out. (read timeout=20)", "BILIBILI_NETWORK_TIMEOUT"),
        ("ERROR: ('Connection aborted.', ConnectionResetError(10054, ...))", "BILIBILI_NETWORK_RESET"),
        ("ERROR: [SSL: CERTIFICATE_VERIFY_FAILED] certificate verify failed", "BILIBILI_NETWORK_TLS"),
        ("ERROR: HTTP Error 403: Forbidden", "BILIBILI_HTTP_403"),
        ("ERROR: HTTP Error 412: Precondition Failed", "BILIBILI_HTTP_412"),
        ("ERROR: Requested format is not available", "BILIBILI_FORMAT_UNAVAILABLE"),
        ("ERROR: This video requires login or premium membership", "BILIBILI_LOGIN_REQUIRED"),
        ("ERROR: HTTP Error 404: Not Found", "BILIBILI_NOT_FOUND"),
        ("ERROR: something totally unexpected", "DOWNLOAD_FAILED"),
    ],
)
def test_bilibili_errors_are_triaged(error, expected) -> None:
    assert _classify(error)["error_code"] == expected


def test_network_advice_states_system_proxy_without_changing_it(monkeypatch) -> None:
    monkeypatch.setattr(video_service, "system_proxy_status", lambda: {"supported": True, "enabled": False})
    result = _classify("ERROR: getaddrinfo failed")
    assert "未开启" in result["suggestion"]
    assert "不要在这个软件里改系统代理" in result["suggestion"]
    assert result["system_proxy"] == {"supported": True, "enabled": False}

    monkeypatch.setattr(video_service, "system_proxy_status", lambda: {"supported": True, "enabled": True})
    enabled = _classify("ERROR: getaddrinfo failed")
    assert "已开启" in enabled["suggestion"]


def test_unknown_proxy_state_is_reported_honestly(monkeypatch) -> None:
    monkeypatch.setattr(video_service, "system_proxy_status", lambda: {"supported": True, "enabled": None})
    result = _classify("ERROR: HTTP Error 403: Forbidden")
    assert "无法读取" in result["suggestion"]


def test_network_failure_wins_over_video_level_markers(monkeypatch) -> None:
    """错误文本同时含网络与格式字样时，先按网络问题指导（否则会让人去改链接）。"""
    monkeypatch.setattr(video_service, "system_proxy_status", lambda: {"supported": True, "enabled": False})
    result = _classify("ERROR: Requested format is not available; connection reset by peer")
    assert result["error_code"] == "BILIBILI_NETWORK_RESET"


def test_douyin_errors_are_not_misrouted(monkeypatch) -> None:
    result = video_service.normalize_video_download_error(
        "https://www.douyin.com/video/123", "ERROR: HTTP Error 412: Precondition Failed"
    )
    assert not str(result.get("error_code") or "").startswith("BILIBILI_")


def test_system_proxy_status_is_read_only_and_never_raises() -> None:
    """读取代理状态不能抛异常，也不能写入任何设置。"""
    status = video_service.system_proxy_status()
    assert set(status) == {"supported", "enabled"}
    assert status["enabled"] in (True, False, None)
