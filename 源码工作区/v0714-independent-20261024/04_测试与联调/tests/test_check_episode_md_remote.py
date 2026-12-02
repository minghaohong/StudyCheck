"""SC-41 远端分 P 校验测试（2026-12-01）：--verify-remote / ±2s 容差 / 24h 缓存。

主干工具 ``tools/verify/check_episode_md.py`` 已有这三项（2026-12-01 入主干，
见 plans/SC-41-verify.md 修订备注）；本文件是它们的回归测试，全部用临时
fixture/临时缓存目录，不联网、不依赖真实学生 MD。

- --verify-remote：CLI  flag 存在、--help 只出现一次；fixture 模式下正向过、错链拦；
- ±2s：本地时长与远端差 2 秒放行、差 3 秒报 ERROR（含“±2s”字样）；
- 24h 缓存：命中返回 "cache"、过期后离线模式取不到（TTL=86400 秒）。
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

# fixture 真值：BV1tDsgzxECr p=1 是 289s、p=2 是 519s（与仓库
# docs/evidence/SC-41/remote-fixture.json 同值，测试自带副本，不依赖 docs）。
FIXTURE_PAGES = [
    {"page": 1, "duration": 289, "part": "001_Python 入门"},
    {"page": 2, "duration": 519, "part": "002_Python 概述"},
]

VALID_MD = """# 控样｜逐集作业

## 逐集学习任务

- P001 Python 入门第 1 讲｜04:49｜https://www.bilibili.com/video/BV1tDsgzxECr/?p=1
  - 题目：第 1 讲：结合本集内容，说明一个核心概念并给出可验证的操作步骤。
- P002 Python 入门第 2 讲｜08:39｜https://www.bilibili.com/video/BV1tDsgzxECr/?p=2
  - 题目：第 2 讲：结合本集内容，说明一个核心概念并给出可验证的操作步骤。
"""


def _write(tmp_path: Path, name: str, text: str) -> Path:
    path = tmp_path / name
    path.write_text(text, encoding="utf-8")
    return path


def _fixture(tmp_path: Path) -> Path:
    path = tmp_path / "remote-fixture.json"
    path.write_text(
        json.dumps({"BV1tDsgzxECr": {"pages": FIXTURE_PAGES}}, ensure_ascii=False),
        encoding="utf-8",
    )
    return path


def _remote(tmp_path: Path, fixture: Path | None = None, **kwargs):
    return check_episode_md.RemoteResolver(
        cache_dir=tmp_path / "cache", fixture=fixture, **kwargs
    )


def test_verify_remote_flag_exists_once_in_help():
    result = subprocess.run(
        [sys.executable, str(CHECK_SCRIPT), "--help"],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
    )
    assert result.returncode == 0
    assert result.stdout.count("verify-remote") == 1


def test_remote_passes_when_durations_match_fixture(tmp_path):
    path = _write(tmp_path, "valid.md", VALID_MD)
    result = check_episode_md.check_file(path, _remote(tmp_path, _fixture(tmp_path)))
    remote_errors = [e for e in result["errors"] if "远端" in e]
    assert remote_errors == []
    assert len(result["remote_checks"]) == 2
    assert all(c["ok"] for c in result["remote_checks"])
    assert result["remote_checks"][0]["source"] == "fixture"


def test_remote_flags_wrong_part_link(tmp_path):
    # P001 挂了 ?p=2 的链接：本地 289s vs 远端 p=2 的 519s，偏差超容差。
    bad = VALID_MD.replace("?p=1", "?p=2", 1)
    path = _write(tmp_path, "wrong-link.md", bad)
    result = check_episode_md.check_file(path, _remote(tmp_path, _fixture(tmp_path)))
    remote_errors = [e for e in result["errors"] if "远端" in e]
    assert len(remote_errors) == 1
    assert "±2s" in remote_errors[0]


@pytest.mark.parametrize("local_mmss,should_pass", [("04:47", True), ("04:46", False)])
def test_tolerance_boundary_is_two_seconds(tmp_path, local_mmss, should_pass):
    # 289s 远端真值：差 2 秒（287s）放行、差 3 秒（286s）报 ERROR。
    text = VALID_MD.replace("04:49", local_mmss, 1)
    path = _write(tmp_path, f"tol-{local_mmss.replace(':', '')}.md", text)
    result = check_episode_md.check_file(path, _remote(tmp_path, _fixture(tmp_path)))
    remote_errors = [e for e in result["errors"] if "远端" in e]
    if should_pass:
        assert remote_errors == []
    else:
        assert len(remote_errors) == 1
        assert "±2s" in remote_errors[0]


def test_cache_ttl_is_24_hours():
    assert check_episode_md.CACHE_TTL_SECONDS == 24 * 3600
    assert check_episode_md.TOLERANCE_SECONDS == 2


def test_cache_hit_returns_cached_pages_offline(tmp_path):
    resolver = check_episode_md.RemoteResolver(
        cache_dir=tmp_path / "cache", offline=True
    )
    resolver._write_cache("BV1tDsgzxECr", FIXTURE_PAGES)
    pages, source = resolver.resolve("BV1tDsgzxECr")
    assert source == "cache"
    assert [p["duration"] for p in pages] == [289, 519]


def test_cache_expired_after_ttl(tmp_path):
    resolver = check_episode_md.RemoteResolver(
        cache_dir=tmp_path / "cache", offline=True, ttl=3600
    )
    resolver._write_cache("BV1tDsgzxECr", FIXTURE_PAGES)
    cache_file = resolver._cache_path("BV1tDsgzxECr")
    payload = json.loads(cache_file.read_text(encoding="utf-8"))
    payload["fetched_at"] = time.time() - 7200  # 2 小时前，超过 1 小时 TTL
    cache_file.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    pages, source = resolver.resolve("BV1tDsgzxECr")
    assert pages is None  # 过期缓存不命中；离线模式又无处可取
    assert "offline" in source


def test_cli_verify_remote_passes_and_blocks(tmp_path):
    fixture = _fixture(tmp_path)
    good = _write(tmp_path, "good.md", VALID_MD)
    bad = _write(tmp_path, "bad.md", VALID_MD.replace("?p=1", "?p=2", 1))
    ok_run = subprocess.run(
        [sys.executable, str(CHECK_SCRIPT), str(good),
         "--verify-remote", "--remote-fixture", str(fixture)],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
    )
    assert ok_run.returncode == 0, ok_run.stdout + ok_run.stderr
    assert "远端校验通过" in ok_run.stdout
    bad_run = subprocess.run(
        [sys.executable, str(CHECK_SCRIPT), str(bad),
         "--verify-remote", "--remote-fixture", str(fixture)],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
    )
    assert bad_run.returncode == 1
    assert "[出稿拦截]" in bad_run.stdout
