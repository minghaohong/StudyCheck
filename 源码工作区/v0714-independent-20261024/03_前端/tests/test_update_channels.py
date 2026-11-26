# -*- coding: utf-8 -*-
"""SC-15 开发者版与发布通道回归测试。

守住的契约：
1. stable 客户端永远不接受 dev 清单（哪怕 dev 版本号更大）；
2. dev 客户端接受更新的 dev 构建，也接受同基线/更新基线的 stable 版（毕业）；
3. 清单 channel 缺失按 stable 处理（兼容旧清单），未知 channel 拒绝；
4. dev 清单地址默认从正式地址推导，可显式覆盖；客户端通道配置优先于构建期通道；
5. 热更新版本排序（version_manager.version_tuple）同基线时正式版大于 dev 版。

跑法（在 03_前端目录）：
    py -3.14 -m pytest tests/test_update_channels.py -v
"""
from __future__ import annotations

import json

import pytest

from services import http_compat
from storage import config_store
from update import version_manager
from workflows import update_check

SHA = "a" * 64


def _manifest(**overrides):
    payload = {
        "version": "0.13.0",
        "download_url": "https://xn--0trse316ksta.top/updates/StudyCheckSetup-v0.13.0.exe",
        "file_name": "StudyCheckSetup-v0.13.0.exe",
        "sha256": SHA,
        "changelog": "test",
        "force_update": False,
    }
    payload.update(overrides)
    return payload


def _config(**overrides):
    values = {
        "school_name": "测试学校",
        "assignment_name": "测试作业",
        "codex_model": "",
        "backend_base_url": "https://xn--0trse316ksta.top/studycheck-api",
        "backend_api_token": "",
        "update_manifest_url": "https://xn--0trse316ksta.top/updates/update_manifest.json",
        "allow_submit_when_codex_unavailable": False,
    }
    values.update(overrides)
    return config_store.AppConfig(**values)


# ------------------------------------------------------- 版本解析
def test_parse_channel_version():
    assert update_check.parse_channel_version("0.13.0") == ((0, 13, 0), None)
    assert update_check.parse_channel_version("0.13.0-dev.1") == ((0, 13, 0), 1)
    assert update_check.parse_channel_version("0.13.0-dev.12") == ((0, 13, 0), 12)
    with pytest.raises(ValueError):
        update_check.parse_channel_version("0.13.0-beta.1")
    with pytest.raises(ValueError):
        update_check.parse_channel_version("0.13.0-dev.x")
    with pytest.raises(ValueError):
        update_check.parse_channel_version("")


def test_is_channel_newer_matrix():
    newer = update_check.is_channel_newer
    # stable 客户端：只认更新基线的 stable 清单
    assert newer("0.13.0", "stable", "0.12.1", "stable") is True
    assert newer("0.12.1", "stable", "0.12.1", "stable") is False
    assert newer("0.13.0-dev.1", "dev", "0.12.1", "stable") is False
    assert newer("0.14.0-dev.9", "dev", "0.12.1", "stable") is False
    # dev 客户端 + dev 清单：dev 号递增才算新
    assert newer("0.13.0-dev.2", "dev", "0.13.0-dev.1", "dev") is True
    assert newer("0.13.0-dev.1", "dev", "0.13.0-dev.1", "dev") is False
    assert newer("0.13.0-dev.1", "dev", "0.13.0-dev.2", "dev") is False
    assert newer("0.14.0-dev.1", "dev", "0.13.0-dev.9", "dev") is True
    # dev 客户端 + stable 清单：同基线即“毕业”，低基线不算
    assert newer("0.13.0", "stable", "0.13.0-dev.2", "dev") is True
    assert newer("0.14.0", "stable", "0.13.0-dev.2", "dev") is True
    assert newer("0.12.1", "stable", "0.13.0-dev.2", "dev") is False


# ------------------------------------------------------- 清单解析
def test_parse_manifest_channel_gate():
    dev_payload = _manifest(version="0.13.0-dev.2", channel="dev")
    # stable 客户端：dev 清单再新也不 newer
    got = update_check.parse_manifest_payload(
        dev_payload, current_version="0.12.1", current_channel="stable"
    )
    assert got.channel == "dev"
    assert got.newer is False
    # dev 客户端：dev.2 比 dev.1 新
    got = update_check.parse_manifest_payload(
        dev_payload, current_version="0.13.0-dev.1", current_channel="dev"
    )
    assert got.newer is True
    # dev 客户端：同基线 stable 版是毕业目标
    got = update_check.parse_manifest_payload(
        _manifest(version="0.13.0", channel="stable"),
        current_version="0.13.0-dev.2",
        current_channel="dev",
    )
    assert got.newer is True


def test_parse_manifest_channel_defaults_and_unknown():
    # 旧清单没有 channel 字段：按 stable 处理，行为与改前一致
    got = update_check.parse_manifest_payload(
        _manifest(version="0.13.0"), current_version="0.12.1", current_channel="stable"
    )
    assert got.channel == "stable"
    assert got.newer is True
    # 未知 channel：硬拒绝，不静默当 stable
    with pytest.raises(ValueError):
        update_check.parse_manifest_payload(
            _manifest(version="0.13.0", channel="beta"),
            current_version="0.12.1",
            current_channel="stable",
        )


# ------------------------------------------------------- 清单地址与通道解析
def test_resolve_manifest_url_dev_derives_from_stable(monkeypatch):
    monkeypatch.setattr(update_check, "load_config", lambda: _config())
    req = update_check.resolve_manifest_url("dev")
    assert req.channel == "dev"
    assert req.manifest_url == "https://xn--0trse316ksta.top/updates/update_manifest_dev.json"
    req = update_check.resolve_manifest_url("stable")
    assert req.channel == "stable"
    assert req.manifest_url == "https://xn--0trse316ksta.top/updates/update_manifest.json"


def test_resolve_manifest_url_dev_explicit_url_wins(monkeypatch):
    monkeypatch.setattr(
        update_check,
        "load_config",
        lambda: _config(update_manifest_dev_url="https://example.invalid/dev/manifest.json"),
    )
    req = update_check.resolve_manifest_url("dev")
    assert req.manifest_url == "https://example.invalid/dev/manifest.json"


def test_resolve_client_channel_precedence(monkeypatch):
    # 客户端配置优先于构建期通道
    assert update_check.resolve_client_channel(_config(update_channel="dev")) == "dev"
    assert update_check.resolve_client_channel(_config(update_channel="stable")) == "stable"
    # 配置非法值回落到构建期通道
    monkeypatch.setattr(config_store, "APP_CHANNEL", "dev")
    assert update_check.resolve_client_channel(_config(update_channel="beta")) == "dev"
    assert update_check.resolve_client_channel(_config(update_channel="")) == "dev"
    monkeypatch.setattr(config_store, "APP_CHANNEL", "stable")
    assert update_check.resolve_client_channel(_config(update_channel="")) == "stable"
    # 无配置时只看构建期通道
    assert update_check.resolve_client_channel(None) == "stable"


# ------------------------------------------------------- 拉取端到端
class _FakeResponse:
    def __init__(self, payload: bytes):
        self._payload = payload

    def read(self, *_args, **_kwargs):
        return self._payload

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return False


def test_fetch_update_manifest_dev_client(monkeypatch):
    payload = json.dumps(
        _manifest(version="0.13.0-dev.2", channel="dev"), ensure_ascii=False
    ).encode("utf-8")
    monkeypatch.setattr(http_compat, "urlopen", lambda request, timeout=None: _FakeResponse(payload))
    monkeypatch.setattr(update_check, "load_config", lambda: _config(update_channel="dev"))
    monkeypatch.setattr(config_store, "APP_VERSION", "0.13.0-dev.1")
    got = update_check.fetch_update_manifest("https://example.invalid/update_manifest_dev.json")
    assert got.channel == "dev"
    assert got.remote_version == "0.13.0-dev.2"
    assert got.newer is True


def test_fetch_update_manifest_stable_client_ignores_dev(monkeypatch):
    payload = json.dumps(
        _manifest(version="0.13.0-dev.2", channel="dev"), ensure_ascii=False
    ).encode("utf-8")
    monkeypatch.setattr(http_compat, "urlopen", lambda request, timeout=None: _FakeResponse(payload))
    monkeypatch.setattr(update_check, "load_config", lambda: _config(update_channel="stable"))
    monkeypatch.setattr(config_store, "APP_VERSION", "0.12.1")
    got = update_check.fetch_update_manifest("https://example.invalid/update_manifest_dev.json")
    assert got.newer is False


# ------------------------------------------------------- 热更新版本排序
def test_version_tuple_channel_aware():
    assert version_manager.version_tuple("0.13.0") == (0, 13, 0, 1, 0)
    assert version_manager.version_tuple("0.13.0-dev.2") == (0, 13, 0, 0, 2)
    # 同基线：正式版 > dev 版；dev 号越大越新
    assert version_manager.is_newer("0.13.0", "0.13.0-dev.2") is True
    assert version_manager.is_newer("0.13.0-dev.2", "0.13.0") is False
    assert version_manager.is_newer("0.13.0-dev.2", "0.13.0-dev.1") is True
    assert version_manager.is_newer("0.14.0-dev.1", "0.13.0") is True
    # 旧的三段比较不受影响
    assert version_manager.version_tuple("0.13.0") >= (0, 9, 21)
    assert version_manager.version_tuple("0.9.20") < (0, 9, 21)
