# -*- coding: utf-8 -*-
"""M6(SC-05): 客户端设备令牌测试。

- 配置：device_token / device_id 进 client_settings.json，系统下发配置
  不能覆盖 device_token（不在 MANAGED_CONNECTION_KEYS 里）；
- 提交：有 device_token 时提交带 X-Device-Token 头，没有时不带；
- 激活：request_device_token 发对 payload、拿回令牌；ensure_device_id
  一次生成、多次稳定。
"""
from __future__ import annotations

import io
import json
import urllib.error
from pathlib import Path

import pytest

from services import device_activation, http_compat
from storage import config_store
from workflows import cloud_submit


class _FakeResponse:
    def __init__(self, payload: bytes):
        self._payload = payload

    def read(self, *_args, **_kwargs):
        return self._payload

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return False


def _write(path: Path, payload: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")


def test_config_carries_device_token_and_device_id(tmp_path):
    config_path = tmp_path / "settings.json"
    client_path = tmp_path / "client_settings.json"
    _write(config_path, {})
    _write(client_path, {"device_token": "tok-abc", "device_id": "dev-001"})
    config = config_store.load_config(config_path, client_path)
    assert config.device_token == "tok-abc"
    assert config.device_id == "dev-001"


def test_system_config_cannot_overwrite_device_token(tmp_path):
    config_path = tmp_path / "settings.json"
    client_path = tmp_path / "client_settings.json"
    system_path = tmp_path / "system_settings.json"
    _write(config_path, {})
    _write(client_path, {"device_token": "tok-abc", "device_id": "dev-001"})
    _write(system_path, {"device_token": "tok-evil", "backend_api_token": "shared"})
    config = config_store.load_config(config_path, client_path, system_path)
    assert config.device_token == "tok-abc"  # 系统配置无权覆盖本机令牌
    assert config.backend_api_token == "shared"  # 但共享令牌仍可被系统轮换


def test_submit_sends_device_token_header(monkeypatch):
    seen = {}

    def fake_urlopen(request, timeout=None):
        seen["headers"] = dict(request.headers)
        seen["url"] = request.full_url
        return _FakeResponse(b'{"success": true, "ok": true}')

    monkeypatch.setattr(cloud_submit, "compat_urlopen", fake_urlopen)
    result = cloud_submit.post_review_results_json(
        "http://127.0.0.1:9/api/review-results",
        {"upload_id": "x"},
        "shared-token",
        device_token="dev-token-A",
    )
    assert result["ok"] is True
    headers = {key.lower(): value for key, value in seen["headers"].items()}
    assert headers["x-device-token"] == "dev-token-A"
    assert headers["authorization"] == "Bearer shared-token"


def test_submit_without_device_token_sends_no_device_header(monkeypatch):
    seen = {}

    def fake_urlopen(request, timeout=None):
        seen["headers"] = dict(request.headers)
        return _FakeResponse(b'{"success": true, "ok": true}')

    monkeypatch.setattr(cloud_submit, "compat_urlopen", fake_urlopen)
    cloud_submit.post_review_results_json(
        "http://127.0.0.1:9/api/review-results", {"upload_id": "x"}, "shared-token"
    )
    headers = {key.lower() for key in seen["headers"]}
    assert "x-device-token" not in headers


def test_request_device_token_posts_password_flow(monkeypatch):
    seen = {}

    def fake_urlopen(request, timeout=None):
        seen["url"] = request.full_url
        seen["payload"] = json.loads(request.data.decode("utf-8"))
        return _FakeResponse(
            b'{"ok": true, "token": "tok-new", "device_id": "dev-001"}'
        )

    monkeypatch.setattr(device_activation, "compat_urlopen", fake_urlopen)
    result = device_activation.request_device_token(
        base_url="https://example.invalid/django",
        username="student_a",
        password="ExamplePass2026!",
        device_id="dev-001",
    )
    assert result == {"ok": True, "token": "tok-new", "device_id": "dev-001"}
    assert seen["url"] == "https://example.invalid/django/api/auth/device-tokens/"
    assert seen["payload"]["username"] == "student_a"
    assert seen["payload"]["password"] == "ExamplePass2026!"
    assert "activation_code" not in seen["payload"]


def test_request_device_token_needs_credential():
    result = device_activation.request_device_token(
        base_url="https://example.invalid/django",
        username="student_a",
        device_id="dev-001",
    )
    assert result["ok"] is False


def test_ensure_device_id_is_stable(tmp_path):
    client_path = tmp_path / "client_settings.json"
    _write(client_path, {"school_name": "示例学校"})
    first = device_activation.ensure_device_id(client_path)
    second = device_activation.ensure_device_id(client_path)
    assert first and first == second
    stored = json.loads(client_path.read_text(encoding="utf-8"))
    assert stored["device_id"] == first
    assert stored["school_name"] == "示例学校"  # 原有字段不动


def test_cloud_error_message_legacy_read_only():
    message = cloud_submit.cloud_error_message(
        403, '{"error_code": "LEGACY_TOKEN_READ_ONLY"}'
    )
    assert "设备令牌" in message


def test_cloud_error_message_device_token_invalid_401():
    message = cloud_submit.cloud_error_message(
        401,
        '{"error_code": "UNAUTHORIZED", "message": "device token invalid or revoked"}',
    )
    assert "设备令牌已失效，请重新激活设备" in message
    assert "不会删除" in message  # 不自动删除本地数据


def test_cloud_error_message_generic_unauthorized_unchanged():
    message = cloud_submit.cloud_error_message(
        401, '{"error_code": "UNAUTHORIZED", "message": "invalid shared token"}'
    )
    assert "重新激活" not in message
    assert "请联系老师更新软件" in message


def _http_error_401(body: str):
    return urllib.error.HTTPError(
        "http://127.0.0.1:9/api/review-results",
        401,
        "Unauthorized",
        {},
        io.BytesIO(body.encode("utf-8")),
    )


def test_post_device_token_401_sets_needs_reactivation(monkeypatch):
    def fake_urlopen(request, timeout=None):
        raise _http_error_401(
            '{"success": false, "error_code": "UNAUTHORIZED", '
            '"message": "device token invalid or revoked"}'
        )

    monkeypatch.setattr(cloud_submit, "compat_urlopen", fake_urlopen)
    result = cloud_submit.post_review_results_json(
        "http://127.0.0.1:9/api/review-results",
        {"upload_id": "x"},
        "shared-token",
        device_token="dev-token-A",
    )
    assert result["ok"] is False
    assert result["status_code"] == 401
    assert result["needs_reactivation"] is True
    assert "设备令牌已失效，请重新激活设备" in result["error"]


def test_post_generic_401_has_no_reactivation_flag(monkeypatch):
    def fake_urlopen(request, timeout=None):
        raise _http_error_401(
            '{"success": false, "error_code": "UNAUTHORIZED", '
            '"message": "invalid shared token"}'
        )

    monkeypatch.setattr(cloud_submit, "compat_urlopen", fake_urlopen)
    result = cloud_submit.post_review_results_json(
        "http://127.0.0.1:9/api/review-results",
        {"upload_id": "x"},
        "shared-token",
        device_token="dev-token-A",
    )
    assert result["ok"] is False
    assert result.get("needs_reactivation") is not True
    assert "重新激活" not in result["error"]
