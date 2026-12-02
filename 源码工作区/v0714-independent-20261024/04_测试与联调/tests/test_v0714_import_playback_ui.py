"""v0.7.14 D3/D4/D8 回归：导入期 URL 校验、无本地文件禁止外链、下载进度 UI。

D3：卡片必须行首 `DY###`/编号开头才算任务；链接必须是抖音 `/video/<15–20 位数字>`
    或 `/note/<id>`；非法链接进 `invalid_url_count`/`invalid_urls`，不生成任务。
D4：本地无可用视频文件时，播放页只提示「先拉取视频」，不出现官方页外链。
D8：下载状态输出「下载进度：已完成 X/Y · 预计剩余 … · 当前条已下载 X MB（本条）」，
    与课程进度（#progressPercent，显式标注「课程进度」）分栏。
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

from tests._layout import client_root

CLIENT_ROOT = client_root()
if str(CLIENT_ROOT) not in sys.path:
    sys.path.insert(0, str(CLIENT_ROOT))

from desktop.playback_controller import PlaybackController  # noqa: E402
from learning import md_parser  # noqa: E402
from services import playback_page_service  # noqa: E402

# ---------------------------------------------------------------- D3

CARD_MD = """# 卡片册

DY001 / 第一张卡
候选备用卡｜账号：已知｜类别：01｜时长 未核验
https://www.douyin.com/video/7640385127511641382
1. 问题一
DY002 / 第二张卡
候选备用卡｜账号：已知｜类别：01｜时长 未核验
https://www.douyin.com/note/7652267273159314740
1. 问题二

说明：合法形态是 https://www.douyin.com/video/<19位ID>，不要照抄。
"""


def test_dy_cards_are_recognised_and_placeholder_url_is_invalid(tmp_path: Path) -> None:
    md = tmp_path / "cards.md"
    md.write_text(CARD_MD, encoding="utf-8")
    items = md_parser.extract_video_items(md)
    cards = md_parser.extract_archive_cards(md)
    analysis = md_parser.analyze_markdown_structure(md)

    # DY### 卡片识别（旧正则只认单字母前缀，DY001 识别不到）
    assert [card["card_id"] for card in cards] == ["DY001", "DY002"]
    assert len(items) == 2, "一张卡一条任务：正文说明行里的占位 URL 不能算任务"
    assert all("链接形态" not in item["title"] for item in items)
    assert analysis["invalid_url_count"] == 1
    assert analysis["invalid_urls"][0]["url"] == "https://www.douyin.com/video/"
    assert "作品 ID" in analysis["invalid_urls"][0]["reason"]


def test_douyin_url_shape_rules() -> None:
    ok = [
        "https://www.douyin.com/video/7640385127511641382",
        "https://www.douyin.com/video/76403851275116413",
        "https://www.douyin.com/video/76403851275116413821",
        "https://www.douyin.com/note/7652267273159314740",
    ]
    bad = [
        "https://www.douyin.com/video/",
        "https://www.douyin.com/video/<19位ID>",
        "https://www.douyin.com/video/12345",          # 位数不足
        "https://www.douyin.com/video/123456789012345678901",  # 位数过多
        "https://www.douyin.com/user/abc",
        "https://www.douyin.com/",
    ]
    for url in ok:
        assert md_parser.is_supported_video_url(url) is True, url
        assert md_parser.douyin_url_problem(url) == "", url
    for url in bad:
        assert md_parser.is_supported_video_url(url) is False, url
        assert md_parser.douyin_url_problem(url) != "", url


def test_import_summary_counts_invalid_urls(tmp_path: Path) -> None:
    from workflows import task_config_generate

    md = tmp_path / "cards.md"
    md.write_text(CARD_MD, encoding="utf-8")
    analysis = md_parser.analyze_markdown_structure(md)
    summary = task_config_generate.build_import_summary(
        md, {"homework_fields": []}, analysis=analysis
    )
    assert summary["video_count"] == 2
    assert summary["invalid_url_count"] == 1
    assert summary["invalid_urls"][0]["line"] >= 1
    assert summary["invalid_urls_truncated"] == 0


# ---------------------------------------------------------------- D4

def _render(needs_download: bool) -> str:
    page = {
        "title": "t", "video_url": "/video?token=x", "complete_url": "/complete?token=x",
        "progress_url": "/progress?token=x", "homework_save_url": "/h",
        "attachment_upload_url": "/u", "attachment_delete_url": "/d", "output_hint": "h",
        "homework_fields_html": "", "question_jump_html": "", "homework_tools_attrs": "hidden",
        "homework_hint": "", "has_homework_fields": "false", "draft_key": "k", "session_id": "s",
        "initial_watched_seconds": "0", "initial_last_position_seconds": "0",
        "initial_completed": "false", "online_mode": "false", "online_url": "null",
        "learning_session_expires_at": "null", "learning_session_duration_seconds": "0",
        "needs_download": "true" if needs_download else "false",
    }
    return playback_page_service.render_player_page(page)


def test_player_page_prompts_pull_video_when_no_local_file() -> None:
    html = _render(needs_download=True)
    assert "const needsDownload = true;" in html
    assert "请先在软件里点「拉取视频」下载本条" in html
    assert "video.hidden = true;" in html
    assert "official_page_fallback" not in html


def test_player_page_keeps_normal_flow_when_file_exists() -> None:
    html = _render(needs_download=False)
    assert "const needsDownload = false;" in html


def test_player_renewal_script_is_valid_javascript(tmp_path: Path) -> None:
    import shutil
    import subprocess

    node = shutil.which("node")
    if not node:
        pytest.skip("Node.js unavailable")
    html = _render(needs_download=False)
    script = html.split("<script>", 1)[1].split("</script>", 1)[0]
    target = tmp_path / "player.js"
    target.write_text(script, encoding="utf-8")
    completed = subprocess.run([node, "--check", str(target)], capture_output=True, text=True)
    assert completed.returncode == 0, completed.stderr


def test_open_player_without_local_file_marks_needs_download(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """无本地文件时不再标记 online_mode/官方页兜底，而是 needs_download=True。"""
    import desktop.playback_controller as controller_mod

    logs: list[str] = []
    monkeypatch.setattr(controller_mod.douyin_online, "resolve_online_stream",
                        lambda url, timeout=8: {"ok": False, "error": "blocked"})
    controller = PlaybackController(
        sessions_path=tmp_path / "playback_sessions.json",
        log_callback=logs.append,
        run_on_ui=lambda callback, *args: callback(*args),
        refresh_learning_list=lambda: None,
        student_context_provider=lambda: {},
    )
    controller.open_player(
        tmp_path / "task.md",
        {"id": "v1", "title": "抖音视频", "url": "https://www.douyin.com/video/7640385127511641382"},
        None,
        open_browser=False,
    )
    token = list(controller.sessions.tokens.keys())[-1]
    record = controller.sessions.tokens[token]
    assert record.get("needs_download") is True
    assert record.get("stream_source") == "missing_local_file"
    assert not record.get("online_mode")
    assert not record.get("online_stream_url")
    assert any("拉取视频" in message for message in logs)


# ---------------------------------------------------------------- D8

def test_download_progress_ui_shows_completed_eta_and_separate_course_progress() -> None:
    app_js = (CLIENT_ROOT / "web_ui_probe" / "app.js").read_text(encoding="utf-8")
    html = (CLIENT_ROOT / "web_ui_probe" / "index.html").read_text(encoding="utf-8")
    assert "function formatDownloadStatus" in app_js
    assert "下载进度：" in app_js
    assert "已完成 ${" in app_js and "}${downloadProgress.total}" not in app_js
    assert "预计剩余" in app_js
    assert "当前条已下载" in app_js and "MB（本条）" in app_js
    # 课程进度与下载进度分栏：主页环形进度显式标注「课程进度」
    assert "id=\"progressPercent\"" in html
    assert "课程进度" in html
    assert "homeDownloadStatus" in html and "tasksDownloadStatus" in html


# ---------------------------------------------------------------- 补时审批实时同步

def test_player_page_auto_syncs_resubmit_status_without_reopen() -> None:
    """学生关掉页面再回来，不用重新申请，也不用退出去重进，页面自己同步审批结果。"""
    html = _render(needs_download=False)
    assert "resumeResubmitWatch" in html
    assert "visibilitychange" in html
    assert "setInterval(() => pollResubmit({ silent: true }), 5000)" in html
    assert "老师已批准，正在同步放行时间" in html


def test_player_page_only_touches_locked_fields_when_state_flips() -> None:
    """每秒刷新不能在锁定状态没变时反复写 disabled，否则播放页持续掉帧。"""
    html = _render(needs_download=False)
    assert "windowLockState !== windowOpen" in html


def test_feedback_page_skips_redraw_when_cloud_payload_is_unchanged() -> None:
    """云端轮询拿回同一份数据时不再整页重建，避免结果反馈页滚动/输入卡顿。"""
    app_js = (CLIENT_ROOT / "web_ui_probe" / "app.js").read_text(encoding="utf-8")
    assert "function renderResultsIfChanged(" in app_js
    assert "teacherFeedbackSyncInFlight" in app_js
    assert "15 * 1000" in app_js


# ---------------------------------------------------------------- 补时「领取后计时」

def _render_with_pending_grant() -> str:
    page = {
        "title": "t", "video_url": "/video?token=x", "complete_url": "/complete?token=x",
        "progress_url": "/progress?token=x", "homework_save_url": "/h",
        "attachment_upload_url": "/u", "attachment_delete_url": "/d", "output_hint": "h",
        "homework_fields_html": "", "question_jump_html": "", "homework_tools_attrs": "",
        "homework_hint": "", "has_homework_fields": "true", "draft_key": "k", "session_id": "s",
        "initial_watched_seconds": "0", "initial_last_position_seconds": "0",
        "initial_completed": "false", "online_mode": "false", "online_url": "null",
        "learning_session_expires_at": "0", "learning_session_duration_seconds": "1200",
        "needs_download": "false",
        "initial_window_granted": "false", "initial_grant_pending": "true",
        "pending_window_seconds": "1200", "pending_pickup_expires_at": "1793400000",
        "window_reopenable": "false",
        "resubmit_request_url": "/resubmit-request?token=x",
        "resubmit_status_url": "/resubmit-status?token=x",
        "resubmit_activate_url": "/resubmit-activate?token=x",
    }
    return playback_page_service.render_player_page(page)


def test_player_page_shows_start_button_for_approved_but_unclaimed_grant() -> None:
    """老师批了但还没计时：页面必须给「开始补时」，不能假装窗口已开启。"""
    html = _render_with_pending_grant()
    assert 'id="resubmitActivateButton"' in html
    assert "grantNeedsActivation = true" in html
    assert "/resubmit-activate" in html
    assert "老师已批准补时，点下方「开始补时」后才开始计时。" in html


def test_player_page_never_unlocks_without_activation() -> None:
    """领取前 remaining 必须是 0，激活前不能把输入框解锁。"""
    html = _render_with_pending_grant()
    assert "const windowOpen = remaining > 0;" in html
    assert "request.status === 'approved' && request.needs_activation" in html
