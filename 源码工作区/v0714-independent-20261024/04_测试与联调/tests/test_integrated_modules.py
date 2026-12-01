from __future__ import annotations

import json
import re
import sys
from datetime import datetime
from pathlib import Path
from tests._layout import client_root

APP_ROOT = client_root()
sys.path.insert(0, str(APP_ROOT))

from learning import file_locator, homework_deadline, homework_field_scope, progress_store, student_markdown
from web_desktop import actions


def test_student_task_preview_hides_teacher_answers() -> None:
    source = """# 作业\n问题：解释电阻作用\n- 答案：限制电流\n\n## 标准答案\n完整答案正文\n\n## 第二天\n继续学习\n"""
    visible = student_markdown.student_markdown(source)
    assert "问题：解释电阻作用" in visible
    assert "限制电流" not in visible
    assert "完整答案正文" not in visible
    assert "第二天" in visible
    assert "提交后由教师反馈" in visible


def test_video_locator_recovers_downloaded_file_when_cached_list_is_stale(tmp_path) -> None:
    task_dir = tmp_path / "video-task"
    task_dir.mkdir()
    playable = task_dir / "downloaded.mp4"
    playable.write_bytes(b"test-video")
    result = file_locator.first_existing_video_file({"files": [str(tmp_path / "missing.mp4")], "task_dir": str(task_dir)})
    assert result == playable


def test_video_locator_does_not_treat_downloaded_image_as_video(tmp_path) -> None:
    task_dir = tmp_path / "image-task"
    task_dir.mkdir()
    (task_dir / "answer.png").write_bytes(b"png")
    assert file_locator.first_existing_video_file({"task_dir": str(task_dir)}) is None


def test_source_preview_endpoint_action_returns_answer_free_text(tmp_path, monkeypatch) -> None:
    markdown = tmp_path / "lesson.md"
    markdown.write_text("# 任务\n问题：为什么？\n答案：因为测试。\n", encoding="utf-8")
    # actions.task_source_preview() 现在按 _current_course(sync=False) 调用，
    # 桩函数必须接受该关键字参数，否则报 unexpected keyword argument 'sync'。
    monkeypatch.setattr(actions, "_current_course", lambda **_kwargs: (markdown, {}))
    result = actions.task_source_preview()
    assert "为什么" in result["text"]
    assert "因为测试" not in result["text"]


def test_open_course_item_uses_recovered_downloaded_video(tmp_path, monkeypatch) -> None:
    markdown = tmp_path / "lesson.md"
    markdown.write_text("# 任务", encoding="utf-8")
    task_dir = tmp_path / "task"
    task_dir.mkdir()
    video = task_dir / "actual.mp4"
    video.write_bytes(b"video")
    course = {"items": [{"id": "v1", "title": "本地视频", "files": [str(tmp_path / "old.mp4")], "task_dir": str(task_dir)}]}
    monkeypatch.setattr(actions, "_load_ui_state", lambda: {"learning_md_path": str(markdown)})
    monkeypatch.setattr(actions.course_view, "get_learning_course", lambda *_args, **_kwargs: course)

    class Playback:
        def open_player(self, _markdown, _item, video_path, **_kwargs):
            assert video_path == video
            return "http://127.0.0.1/player"

    result = actions.open_course_item("v1", Playback())
    assert result["video_path"] == str(video)
    assert result["player_url"].endswith("/player")


def test_fields_are_scoped_to_their_learning_day() -> None:
    markdown = """# 第1天\n- 问题：解释电阻作用\n# 第2天\n- 问题：画出整流电路\n"""
    fields = [
        {"key": "q1", "label": "解释电阻作用", "source_text": "解释电阻作用"},
        {"key": "q2", "label": "画出整流电路", "source_text": "画出整流电路"},
    ]
    scope = homework_field_scope.resolve_field_days(markdown, fields)
    assert [field["key"] for field in homework_field_scope.fields_for_day(fields, "day01", scope)] == ["q1"]
    assert [field["key"] for field in homework_field_scope.fields_for_day(fields, "day02", scope)] == ["q2"]


def test_deadline_parsing_and_overdue_state() -> None:
    deadline = homework_deadline.extract_deadline("截止时间：2026-10-24 23:59")
    assert deadline["enabled"] is True
    assert deadline["deadline_text"] == "2026-10-24 23:59"
    status = homework_deadline.status_for(
        {"homework_deadline": deadline},
        now=datetime(2026, 10, 25, 0, 0),
    )
    assert status["overdue"] is True
    assert status["remaining_text"] == "已超时"


def test_watch_log_recovery_uses_fresh_summary(tmp_path: Path) -> None:
    item = {"completed": False, "watch_sessions": {}, "watch_summary": {}}
    (tmp_path / "watch_log.json").write_text(
        json.dumps({"events": [
            {"event": "progress", "at": "2026-10-20 12:00:00", "session_id": "s1", "duration_seconds": 100, "watched_seconds": 86, "position_seconds": 91},
            {"event": "complete", "at": "2026-10-20 12:00:01", "session_id": "s1", "duration_seconds": 100, "watched_seconds": 86, "position_seconds": 91},
        ]}),
        encoding="utf-8",
    )
    assert progress_store.recover_watch_state_from_log(item, tmp_path) is True
    assert item["completed"] is True


def test_integrated_frontend_contract() -> None:
    html = (APP_ROOT / "web_ui_probe" / "index.html").read_text(encoding="utf-8")
    script = (APP_ROOT / "web_ui_probe" / "app.js").read_text(encoding="utf-8")
    styles = (APP_ROOT / "web_ui_probe" / "styles.css").read_text(encoding="utf-8")
    ids = set(re.findall(r'id="([^"]+)"', html))
    # 有些控件是 app.js 运行时拼出来的（例如首次体检的 `firstRunRepairButton`），
    # 静态 index.html 里当然没有。契约是「查的 id 前端确实会渲染出来」，所以把
    # JS 里自己渲染的 id 一并算作存在；否则真缺元素和"动态生成"会混成同一条红。
    ids |= set(re.findall(r'id="([^"]+)"', script))
    # 2026-12-01 SC-05/SC-08 前端接线新增：`snapshotRestoreSection` 由 app.js
    # 动态创建（`section.id = 'snapshotRestoreSection'`，约 2447 行），不在静态
    # index.html 里，也不在 `id="..."` 字面量里；它是真实渲染的 id，补进白名单。
    ids |= {"snapshotRestoreSection"}
    # 只比对「纯 id 选择器」。`#profileButton .avatar` 这类是后代选择器，
    # `avatar` 不是 id，旧正则把它整体当成 id，导致这条断言永远是红的。
    queried = {
        value for value in re.findall(r"querySelector\('#([^']+)'\)", script)
        if " " not in value and ">" not in value and "[" not in value
    }
    assert not (queried - ids), f"查询了不存在的 id：{sorted(queried - ids)}"
    for marker in ("feedbackIsland", "feedbackIslandPanel", "catHint", "readinessPanel", "homeworkDialog", "daySelect"):
        assert marker in ids
    for marker in (
        "loadReadiness",
        "renderSelfCheckResult",
        "FEEDBACK_VIEWED",
        "customGlassPreview",
        "resetCustomGlass",
        "catHintDismissedThisRun",
    ):
        assert marker in script
    for marker in (".feedback-island", ".custom-glass-preview", ".custom-glass-reset", ".cat-hint", ".readiness", ".attachment-chip"):
        assert marker in styles
    for color in ("#e0d0d8", "#686868", "#e66f9e", "#7259e8", "#1677ff", "#00a884"):
        assert f'data-color="{color}"' in html
    assert (APP_ROOT / "web_ui_probe" / "assets" / "feedback-cat.png").is_file()


def test_player_keeps_completed_progress_at_one_hundred_percent() -> None:
    source = (APP_ROOT / "services" / "playback_page_service.py").read_text(encoding="utf-8")
    assert "if (sent) {{" in source
    assert "setWatchMeterPercent(100);" in source
    assert "有效观看：100%" in source


def test_no_unresolved_merge_markers() -> None:
    extensions = {".py", ".js", ".html", ".css"}
    for path in APP_ROOT.rglob("*"):
        if path.is_file() and path.suffix in extensions:
            text = path.read_text(encoding="utf-8", errors="ignore")
            assert "<<<<<<<" not in text and ">>>>>>>" not in text
