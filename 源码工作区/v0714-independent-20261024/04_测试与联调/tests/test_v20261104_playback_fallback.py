"""播放托底：卡顿时给可用路径，且系统播放器不计观看时长（2026-11-04）。

用户反馈 V1/V2（卡顿、音画不同步）时，软件必须能：
- 明确告诉学生卡住了，而不是一直转圈；
- 提供「重试本地播放 / 用系统播放器打开 / 复制诊断」；
- **不因为「用外部播放器打开了」就补观看时长**，否则学习时长监管会被绕过。
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from tests._layout import client_root

CLIENT_ROOT = client_root()
if str(CLIENT_ROOT) not in sys.path:
    sys.path.insert(0, str(CLIENT_ROOT))

from services import playback_page_service  # noqa: E402
from web_desktop import actions  # noqa: E402


@pytest.fixture()
def env(tmp_path, monkeypatch):
    video = tmp_path / "video-0001.mp4"
    video.write_bytes(b"\x00" * 2048)
    item = {
        "id": "video-0001",
        "title": "电阻",
        "video_number": 1,
        "day_key": "day01",
        "task_dir": str(tmp_path),
        "files": [str(video)],
        "active": True,
    }
    course = {"items": [item]}
    markdown = tmp_path / "电路基础.md"
    markdown.write_text("# 电路基础\n", encoding="utf-8")
    monkeypatch.setattr(actions, "_current_course", lambda *a, **k: (markdown, course))
    return SimpleNamespace(video=video, item=item, course=course, markdown=markdown, tmp_path=tmp_path)


def _page(**overrides):
    page = {
        "title": "测试视频",
        "video_url": "/video?token=t",
        "complete_url": "/complete?token=t",
        "progress_url": "/progress?token=t",
        "homework_save_url": "/homework-save?token=t",
        "attachment_upload_url": "/attachment-upload?token=t",
        "attachment_delete_url": "/attachment-delete?token=t",
        "output_hint": "homework",
        "homework_fields_html": "<section>x</section>",
        "question_jump_html": "<span>q</span>",
        "item_id_json": json.dumps("video-0001"),
        "draft_key": "k",
        "session_id": "s",
        "initial_watched_seconds": "0",
        "initial_last_position_seconds": "0",
        "initial_completed": "false",
        "online_mode": "false",
        "needs_download": "false",
        "online_url": '""',
        "learning_session_expires_at": "0",
        "learning_session_duration_seconds": "0",
    }
    page.update(overrides)
    return page


def test_player_page_renders_playback_fallback_controls() -> None:
    html = playback_page_service.render_player_page(_page())

    assert 'id="playbackHelp"' in html
    assert 'id="retryPlaybackButton"' in html
    assert 'id="openExternalButton"' in html
    assert 'id="copyDiagnosticsButton"' in html
    assert 'const playbackItemId = "video-0001";' in html
    assert "{{" not in html, "模板必须已展开成单花括号"
    # 卡顿判定与三条托底路径都要在页面里
    assert "['waiting', 'stalled']" in html
    assert "/api/playback/external" in html
    assert "/api/playback/diagnostics" in html
    assert "playbackUnavailable ? 'pause' : eventName" in html


def test_open_external_opens_file_without_crediting_watch_time(env, monkeypatch) -> None:
    opened: list[str] = []
    monkeypatch.setattr(actions.os, "startfile", lambda path: opened.append(str(path)), raising=False)

    result = actions.open_video_external("video-0001")

    assert opened == [str(env.video)]
    assert result["opened"] is True
    assert result["watch_credit"] == "not_counted"
    assert "不计入" in result["note"]
    # 外部播放只在文件系统层面发生：卡片上不能出现新的观看会话
    assert "watch_sessions" not in env.item


def test_open_external_refuses_when_file_is_missing(env, monkeypatch) -> None:
    monkeypatch.setattr(actions.os, "startfile", lambda path: None, raising=False)
    env.video.unlink()

    with pytest.raises(ValueError) as excinfo:
        actions.open_video_external("video-0001")
    assert "本地还没有" in str(excinfo.value) or "不存在" in str(excinfo.value)


def test_diagnostics_report_file_facts_even_when_probe_cannot_parse(env) -> None:
    """假 mp4（探测读不出流）也要返回文件事实，而不是抛异常。"""
    detail = actions.playback_diagnostics("video-0001")

    assert detail["file"]["exists"] is True
    assert detail["file"]["size_bytes"] == 2048
    assert detail["item_id"] == "video-0001"
    assert detail["playback"]["mode"] == "local_file"
    # 探测结果要么是媒体事实，要么是明确的失败原因，二选一
    assert "has_video" in detail["media"] or "error" in detail["media"]


def test_diagnostics_explain_missing_file(env) -> None:
    env.video.unlink()
    detail = actions.playback_diagnostics("video-0001")

    assert detail["file"]["exists"] is False
    assert "error" in detail["media"]
    # 文件被删后定位不到，措辞是「本地没有视频文件」；重点是要给出可读原因。
    assert "没有视频文件" in detail["media"]["error"] or "不存在" in detail["media"]["error"]
