"""抖音远端核对测试（2026-12-04，item01 补丁 A）：--verify-remote 认抖音作品链接。

主干工具 ``tools/verify/check_episode_md.py`` 的抖音分支（2026-12-04 入补丁，
见 item01 交回报告）；本文件是它的回归测试，全部用临时 fixture/临时缓存
目录/注入 fetcher，不联网、不依赖真实学生 MD。

- 解析：只认 ``douyin.com/video/<数字>``（含 www./m./iesdouyin.com），
  图文 ``/note/``、短链 ``v.douyin.com``、B 站链接都不认；
- fixture：键 ``DY-<作品id>``，``{"duration": 秒}``；
- 缓存：``douyin_<sha16>.json``，24h TTL，与 B 站缓存同口径；
- 注入 fetcher 优先于真实网络；无会话、无 fixture、无缓存时报
  ``douyin-live-unavailable``，不谎称通过；
- check_file：抖音卡本地 0 时长 + 远端有值时明确报错（先把平台时长写进卡片行）。
"""
from __future__ import annotations

import json
import subprocess
import sys
import time
from pathlib import Path

import pytest

from tests._layout import client_root

CLIENT_ROOT = client_root()
if str(CLIENT_ROOT) not in sys.path:
    sys.path.insert(0, str(CLIENT_ROOT))

TOOLS_ROOT = CLIENT_ROOT.parent / "tools" / "verify"
if str(TOOLS_ROOT) not in sys.path:
    sys.path.insert(0, str(TOOLS_ROOT))

import check_episode_md  # noqa: E402

CHECK_SCRIPT = TOOLS_ROOT / "check_episode_md.py"

VIDEO_ID = "7374696816656403766"
DURATION = 173  # 02:53

VALID_DY_MD = """# 控样｜逐集作业

## 逐集学习任务

- P001 激光焊接第 1 讲｜02:53｜https://www.douyin.com/video/7374696816656403766
  - 题目：第 1 讲：结合本集内容，说明一个核心概念并给出可验证的操作步骤。
- P002 激光焊接第 2 讲｜04:12｜https://www.douyin.com/video/7374698534412553535
  - 题目：第 2 讲：结合本集内容，说明一个核心概念并给出可验证的操作步骤。
"""


def _write(tmp_path: Path, name: str, text: str) -> Path:
    path = tmp_path / name
    path.write_text(text, encoding="utf-8")
    return path


def _fixture(tmp_path: Path, durations: dict | None = None) -> Path:
    payload = {
        "DY-7374696816656403766": {"duration": 173},
        "DY-7374698534412553535": {"duration": 252},
    }
    if durations is not None:
        payload = durations
    path = tmp_path / "remote-fixture.json"
    path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    return path


def _remote(tmp_path: Path, fixture: Path | None = None, **kwargs):
    return check_episode_md.RemoteResolver(
        cache_dir=tmp_path / "cache", fixture=fixture, **kwargs
    )


@pytest.mark.parametrize("url,expected", [
    ("https://www.douyin.com/video/7374696816656403766", "7374696816656403766"),
    ("https://www.douyin.com/video/7374696816656403766?previous_page=app_code_link", "7374696816656403766"),
    ("https://douyin.com/video/7374696816656403766", "7374696816656403766"),
    ("https://m.douyin.com/video/7374696816656403766", "7374696816656403766"),
    ("https://www.iesdouyin.com/video/7374696816656403766", "7374696816656403766"),
    ("https://www.douyin.com/note/7374696816656403766", None),
    ("https://v.douyin.com/abcDEF1/", None),
    ("https://www.bilibili.com/video/BV1tDsgzxECr/?p=1", None),
    ("", None),
])
def test_extract_douyin_id(url, expected):
    assert check_episode_md.extract_douyin_id(url) == expected


def test_douyin_fixture_resolve_and_miss(tmp_path):
    resolver = _remote(tmp_path, _fixture(tmp_path))
    assert resolver.resolve_douyin(VIDEO_ID) == (173, "fixture")
    assert resolver.resolve_douyin("9999999999999999999") == (None, "fixture-miss")


def test_douyin_cache_hit_returns_cached_duration_offline(tmp_path):
    resolver = check_episode_md.RemoteResolver(
        cache_dir=tmp_path / "cache", offline=True
    )
    resolver._write_douyin_cache(VIDEO_ID, DURATION)
    assert resolver.resolve_douyin(VIDEO_ID) == (DURATION, "cache")


def test_douyin_cache_expired_after_ttl(tmp_path):
    resolver = check_episode_md.RemoteResolver(
        cache_dir=tmp_path / "cache", offline=True, ttl=3600
    )
    resolver._write_douyin_cache(VIDEO_ID, DURATION)
    cache_file = resolver._douyin_cache_path(VIDEO_ID)
    payload = json.loads(cache_file.read_text(encoding="utf-8"))
    payload["fetched_at"] = time.time() - 7200  # 2 小时前，超过 1 小时 TTL
    cache_file.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    seconds, source = resolver.resolve_douyin(VIDEO_ID)
    assert seconds is None  # 过期缓存不命中；离线模式又无处可取
    assert "offline" in source


def test_douyin_injected_fetcher_beats_live(tmp_path):
    resolver = _remote(tmp_path, douyin_fetcher=lambda video_id: 200)
    assert resolver.resolve_douyin(VIDEO_ID) == (200, "injected")


def test_douyin_injected_fetcher_failure_reports_unavailable(tmp_path):
    def _boom(video_id):
        raise RuntimeError("no network in test")

    resolver = _remote(tmp_path, douyin_fetcher=_boom)
    seconds, source = resolver.resolve_douyin(VIDEO_ID)
    assert seconds is None
    assert "douyin-live-unavailable" in source


def test_check_file_douyin_passes_with_fixture(tmp_path):
    path = _write(tmp_path, "valid-dy.md", VALID_DY_MD)
    result = check_episode_md.check_file(path, _remote(tmp_path, _fixture(tmp_path)))
    remote_errors = [e for e in result["errors"] if "远端" in e]
    assert remote_errors == []
    assert len(result["remote_checks"]) == 2
    assert all(c["ok"] for c in result["remote_checks"])
    assert all(c["platform"] == "douyin" for c in result["remote_checks"])
    assert result["remote_checks"][0]["source"] == "fixture"
    assert result["remote_checks"][0]["remote_seconds"] == 173


def test_check_file_douyin_mismatch_over_tolerance(tmp_path):
    # 本地 02:53=173s，fixture 改成 176s：差 3 秒，超 ±2s 容差。
    fixture = _fixture(tmp_path, {"DY-7374696816656403766": {"duration": 176},
                                  "DY-7374698534412553535": {"duration": 252}})
    path = _write(tmp_path, "mismatch-dy.md", VALID_DY_MD)
    result = check_episode_md.check_file(path, _remote(tmp_path, fixture))
    remote_errors = [e for e in result["errors"] if "远端" in e]
    assert len(remote_errors) == 1
    assert "±2s" in remote_errors[0]


def test_check_file_douyin_local_zero_names_remote_seconds(tmp_path):
    # 本地未声明时长（00:00:00）+ 远端 173s：报错要写清远端值与处理办法。
    text = VALID_DY_MD.replace("02:53", "00:00:00", 1)
    path = _write(tmp_path, "zero-dy.md", text)
    result = check_episode_md.check_file(path, _remote(tmp_path, _fixture(tmp_path)))
    remote_errors = [e for e in result["errors"] if "远端" in e]
    assert len(remote_errors) == 1
    assert "173s" in remote_errors[0]
    assert "先把平台时长写进卡片行" in remote_errors[0]


def test_check_file_douyin_missing_fixture_entry(tmp_path):
    fixture = _fixture(tmp_path, {"DY-7374698534412553535": {"duration": 252}})
    path = _write(tmp_path, "miss-dy.md", VALID_DY_MD)
    result = check_episode_md.check_file(path, _remote(tmp_path, fixture))
    remote_errors = [e for e in result["errors"] if "远端" in e]
    assert len(remote_errors) == 1
    assert "fixture-miss" in remote_errors[0]


def test_cli_douyin_cookie_flag_exists_once_in_help():
    result = subprocess.run(
        [sys.executable, str(CHECK_SCRIPT), "--help"],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
    )
    assert result.returncode == 0
    assert result.stdout.count("douyin-cookie-file") == 1


def test_cli_douyin_fixture_passes(tmp_path):
    fixture = _fixture(tmp_path)
    good = _write(tmp_path, "good-dy.md", VALID_DY_MD)
    run = subprocess.run(
        [sys.executable, str(CHECK_SCRIPT), str(good),
         "--verify-remote", "--remote-fixture", str(fixture)],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
    )
    assert run.returncode == 0, run.stdout + run.stderr
    assert "远端校验通过" in run.stdout
