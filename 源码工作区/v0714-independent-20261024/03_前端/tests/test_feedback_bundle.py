"""SC-13 反馈包打包测试：最近 3 份日志 + update_state.json + 环境摘要。"""
from __future__ import annotations

import hashlib
import importlib
import json
import os
import socket
import sys
import tempfile
import time
import zipfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


@pytest.fixture
def bundle(monkeypatch):
    """每个用例独立 user_data，隔离落盘。"""
    tmp = Path(tempfile.mkdtemp(prefix="feedback-bundle-test-"))
    monkeypatch.setenv("STUDYCHECK_USER_DATA_DIR", str(tmp))
    monkeypatch.delenv("STUDYCHECK_TELEMETRY_ENABLED", raising=False)
    import storage.path_context as pc

    importlib.reload(pc)
    import services.feedback_bundle as fb

    importlib.reload(fb)
    fb.path_context = pc
    yield fb, tmp


def _zip_texts(manifest: dict) -> dict[str, str]:
    with zipfile.ZipFile(manifest["bundle_path"]) as zf:
        return {name: zf.read(name).decode("utf-8", errors="replace") for name in zf.namelist()}


def test_bundle_includes_logs_state_and_env(bundle):
    """反馈包：含最近日志 + update_state.json + 环境摘要；敏感值与评分标记全无。"""
    fb, tmp = bundle
    logs_dir = tmp / "logs"
    logs_dir.mkdir(parents=True)
    (logs_dir / "studycheck.log").write_text(
        "2026-12-01 04:00:00 INFO 启动成功\n"
        "2026-12-01 04:01:00 ERROR 提交失败 token=supersecretvalue\n"
        "Authorization: Bearer SECRETTOKEN123 调接口\n"
        "STUDYCHECK_EVAL_V1 hidden block 必须去掉\n"
        "参考答案：Q1=XYZ\n"
        "作答正文：我的答案正文\n",
        encoding="utf-8",
    )
    (logs_dir / "studycheck.log.1").write_text("2026-11-30 10:00:00 INFO 旧日志一行\n", encoding="utf-8")
    (tmp / "update_state.json").write_text(
        json.dumps({"version": "0.13.0", "status": "ok"}, ensure_ascii=False),
        encoding="utf-8",
    )

    manifest = fb.build_feedback_bundle(output_path=tmp / "bundle.zip")
    assert Path(manifest["bundle_path"]).is_file()
    assert manifest["total_bytes"] > 0
    kinds = {entry["kind"] for entry in manifest["entries"]}
    assert kinds == {"log", "update_state", "environment"}
    assert sum(1 for e in manifest["entries"] if e["kind"] == "log") == 2
    for entry in manifest["entries"]:
        assert set(entry) >= {"name", "kind", "reason", "size", "sha256", "status"}
        assert entry["reason"]
        assert entry["size"] >= 0
        assert len(entry["sha256"]) == 64

    texts = _zip_texts(manifest)
    assert "manifest.json" in texts
    assert "environment.json" in texts
    env = json.loads(texts["environment.json"])
    assert env["app_version"] or env["platform"]
    assert "telemetry_enabled" in env
    assert "update_state.json" in texts
    assert "0.13.0" in texts["update_state.json"]

    log_text = texts["logs/studycheck.log"]
    assert "启动成功" in log_text  # 正常内容保留
    for needle in (
        "supersecretvalue",
        "SECRETTOKEN123",
        "STUDYCHECK_EVAL_V1",
        "STUDYCHECK_MD_SPEC",
        "Q1=XYZ",
        "我的答案正文",
    ):
        assert needle not in log_text, needle
    # 清单里 excluded_markers 本来就会列出被排除的标记名（审计用），只查敏感值不外泄。
    for needle in ("supersecretvalue", "SECRETTOKEN123", "Q1=XYZ", "我的答案正文"):
        assert needle not in json.dumps(manifest, ensure_ascii=False), needle

    # 清单里的 size/sha256 与包内实际内容一致。
    with zipfile.ZipFile(manifest["bundle_path"]) as zf:
        for entry in manifest["entries"]:
            if entry["status"] != "included":
                continue
            data = zf.read(entry["name"])
            assert entry["size"] == len(data)
            assert entry["sha256"] == hashlib.sha256(data).hexdigest()


def test_bundle_only_recent_three_logs(bundle):
    """反馈包：5 份日志只取最近 3 份（按修改时间）。"""
    fb, tmp = bundle
    logs_dir = tmp / "logs"
    logs_dir.mkdir(parents=True)
    now = time.time()
    for index in range(5):
        path = logs_dir / f"app-{index}.log"
        path.write_text(f"log {index}\n", encoding="utf-8")
        os.utime(path, (now - (5 - index) * 60, now - (5 - index) * 60))

    manifest = fb.build_feedback_bundle(output_path=tmp / "bundle.zip")
    log_entries = [e for e in manifest["entries"] if e["kind"] == "log"]
    assert len(log_entries) == 3
    assert {e["name"] for e in log_entries} == {
        "logs/app-4.log",
        "logs/app-3.log",
        "logs/app-2.log",
    }


def test_bundle_missing_files_do_not_crash(bundle):
    """文件缺失不崩：无 logs 目录、无 update_state.json，仍出包、记 missing。"""
    fb, tmp = bundle
    manifest = fb.build_feedback_bundle(output_path=tmp / "bundle.zip")
    assert Path(manifest["bundle_path"]).is_file()
    state = [e for e in manifest["entries"] if e["kind"] == "update_state"]
    assert len(state) == 1 and state[0]["status"] == "missing"
    assert state[0]["reason"] == "missing"
    assert any(e["kind"] == "environment" and e["status"] == "included" for e in manifest["entries"])
    texts = _zip_texts(manifest)
    assert "environment.json" in texts


def test_bundle_offline_does_not_crash(bundle, monkeypatch):
    """断网不崩：socket 全禁，打包照常完成。"""
    fb, tmp = bundle
    (tmp / "logs").mkdir(parents=True)
    (tmp / "logs" / "studycheck.log").write_text("INFO ok\n", encoding="utf-8")

    def _no_socket(*args, **kwargs):
        raise OSError("network disabled in test")

    monkeypatch.setattr(socket, "socket", _no_socket)
    manifest = fb.build_feedback_bundle(output_path=tmp / "bundle.zip")
    assert Path(manifest["bundle_path"]).is_file()
    assert "error" not in manifest


def test_bundle_truncates_oversize_log(bundle):
    """大小限制：超 1MB 的日志截断入包，并标 truncated。"""
    fb, tmp = bundle
    logs_dir = tmp / "logs"
    logs_dir.mkdir(parents=True)
    (logs_dir / "studycheck.log").write_text("x" * (2 * 1024 * 1024), encoding="utf-8")

    manifest = fb.build_feedback_bundle(output_path=tmp / "bundle.zip")
    entry = [e for e in manifest["entries"] if e["kind"] == "log"][0]
    assert entry["truncated"] is True
    assert entry["size"] <= fb.MAX_FILE_BYTES + 256
    assert manifest["total_bytes"] <= fb.MAX_TOTAL_BYTES
