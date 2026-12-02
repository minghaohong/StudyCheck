from __future__ import annotations

import json
from datetime import date, timedelta
from pathlib import Path
import sys


DEBUG_DIR = Path(__file__).resolve().parents[2] / "debug"
if str(DEBUG_DIR) not in sys.path:
    sys.path.insert(0, str(DEBUG_DIR))

from storage import path_context  # noqa: E402
from web_desktop import actions, state  # noqa: E402


def test_study_activity_counts_real_days_and_current_streak():
    today = date.today()
    yesterday = today - timedelta(days=1)
    old_day = today - timedelta(days=5)
    items = [
        {"day_key": yesterday.isoformat(), "watch_seconds": 900, "completed": True, "homework_status": "saved"},
        {"day_key": today.isoformat(), "watch_seconds": 300, "completed": False, "homework_status": "not_started"},
        {"day_key": old_day.isoformat(), "watch_seconds": 0, "completed": False, "homework_status": "not_started"},
    ]
    submissions = [{"updated_at": f"{old_day.isoformat()} 12:00:00"}]

    result = state._study_activity(items, submissions)

    assert result["total_days"] == 3
    assert result["streak_days"] == 2
    by_day = {row["date"]: row for row in result["days"]}
    assert by_day[yesterday.isoformat()]["watch_seconds"] == 900
    assert by_day[old_day.isoformat()]["submissions"] == 1


def test_study_activity_does_not_count_unstarted_task_as_learning_day():
    result = state._study_activity(
        [{"day_key": date.today().isoformat(), "watch_seconds": 0, "completed": False, "homework_status": "not_started"}],
        [],
    )

    assert result == {"total_days": 0, "streak_days": 0, "days": []}


def test_snapshot_reads_profile_and_latest_course_without_writing(tmp_path, monkeypatch):
    config_dir = tmp_path / "config"
    data_dir = tmp_path / "data"
    config_dir.mkdir()
    data_dir.mkdir()
    ui_state_path = config_dir / "ui_state.json"
    progress_path = data_dir / "learning_progress.json"
    markdown_path = tmp_path / "teacher-task.md"
    markdown_path.write_text("# 隔离测试任务", encoding="utf-8")
    ui_state_path.write_text(
        json.dumps(
            {
                "student_name": "隔离测试学生",
                "school_name": "隔离测试学校",
                "learning_md_path": str(markdown_path),
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    progress_path.write_text(
        json.dumps(
            {
                "courses": {
                    "course-1": {
                        "title": "真实状态映射测试",
                        "markdown_path": str(markdown_path),
                        "updated_at": "2026-10-09 10:00:00",
                        "items": {
                            "video-1": {"index": 1, "title": "第一课", "active": True, "completed": True},
                            "video-2": {"index": 2, "title": "第二课", "active": True, "completed": False},
                        },
                    }
                }
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    before = progress_path.read_bytes()
    monkeypatch.setattr(path_context, "UI_STATE_PATH", ui_state_path)
    monkeypatch.setattr(path_context, "DATA_DIR", data_dir)

    payload = state.snapshot()

    assert payload["profile"] == {
        "student_name": "隔离测试学生",
        "school_name": "隔离测试学校",
        "recovery_code": "",
        "cloud_updated_at": "",
    }
    assert payload["course"]["title"] == "真实状态映射测试"
    assert payload["course"]["completed_count"] == 1
    assert payload["course"]["total_count"] == 2
    assert payload["course"]["percent"] == 50
    assert progress_path.read_bytes() == before


def test_snapshot_exposes_completed_self_check_and_cloud_receipt(tmp_path, monkeypatch):
    config_dir = tmp_path / "config"
    data_dir = tmp_path / "data"
    config_dir.mkdir()
    data_dir.mkdir()
    (config_dir / "ui_state.json").write_text(
        json.dumps({"student_name": "隔离测试学生", "school_name": "隔离学校"}, ensure_ascii=False),
        encoding="utf-8",
    )
    monkeypatch.setattr(path_context, "UI_STATE_PATH", config_dir / "ui_state.json")
    monkeypatch.setattr(path_context, "DATA_DIR", data_dir)
    monkeypatch.setattr(
        state.submission_store,
        "list_submissions_by_student",
        lambda *_args: [{
            "id": "local-001",
            "assignment_name": "状态映射作业",
            "status": "submitted",
            "self_check_json": json.dumps({"passed": True, "status": "passed", "summary": "自查通过"}),
            "cloud_receipt_json": json.dumps({"submission_id": "cloud-001", "version": 2}),
            "cloud_status": "received",
            "cloud_submitted_at": "2026-10-10T13:00:00+08:00",
            "updated_at": "2026-10-10T13:00:00+08:00",
        }],
    )

    result = state.snapshot()["results"][0]

    assert result["check_status"] == "passed"
    assert result["cloud_status"] == "received"
    assert result["submission_id"] == "cloud-001"
    assert result["submission_version"] == 2


def test_import_markdown_uses_isolated_imports_and_remembers_selection(tmp_path, monkeypatch):
    imports_dir = tmp_path / "imports"
    ui_state_path = tmp_path / "config" / "ui_state.json"
    monkeypatch.setattr(path_context, "IMPORTS_DIR", imports_dir)
    monkeypatch.setattr(path_context, "UI_STATE_PATH", ui_state_path)
    parsed: list[Path] = []

    def fake_initialize(path: Path):
        parsed.append(path)
        return {"title": "隔离导入课程", "total_count": 3}

    monkeypatch.setattr(actions.import_md, "initialize_course", fake_initialize)

    result = actions.import_markdown("老师发布的任务.md", "# 学习任务\n\n测试内容")

    imported = Path(result["markdown_path"])
    assert imported.parent == imports_dir
    assert imported.read_text(encoding="utf-8").startswith("# 学习任务")
    assert parsed == [imported]
    assert result["title"] == "隔离导入课程"
    saved_state = json.loads(ui_state_path.read_text(encoding="utf-8"))
    assert saved_state["learning_md_path"] == str(imported)


def test_import_markdown_rejects_wrong_suffix_without_creating_files(tmp_path, monkeypatch):
    imports_dir = tmp_path / "imports"
    monkeypatch.setattr(path_context, "IMPORTS_DIR", imports_dir)

    try:
        actions.import_markdown("not-a-task.txt", "plain text")
    except ValueError as exc:
        assert ".md" in str(exc)
    else:
        raise AssertionError("wrong suffix must be rejected")
    assert not imports_dir.exists()


def test_open_course_item_uses_existing_video_and_playback_controller(tmp_path, monkeypatch):
    markdown_path = tmp_path / "course.md"
    video_path = tmp_path / "lesson.mp4"
    markdown_path.write_text("# course", encoding="utf-8")
    video_path.write_bytes(b"isolated-video-fixture")
    ui_state_path = tmp_path / "config" / "ui_state.json"
    ui_state_path.parent.mkdir()
    ui_state_path.write_text(json.dumps({"learning_md_path": str(markdown_path)}), encoding="utf-8")
    monkeypatch.setattr(path_context, "UI_STATE_PATH", ui_state_path)
    monkeypatch.setattr(
        actions.course_view,
        "get_learning_course",
        lambda _path, sync=False: {
            "items": [{"id": "video-1", "title": "真实播放入口", "files": [str(video_path)]}]
        },
    )

    class FakePlayback:
        opened = None

        def open_player(self, markdown, item, video):
            self.opened = (markdown, item, video)

    playback = FakePlayback()
    result = actions.open_course_item("video-1", playback)

    assert result["title"] == "真实播放入口"
    assert playback.opened == (markdown_path, {"id": "video-1", "title": "真实播放入口", "files": [str(video_path)]}, video_path)


def test_download_current_course_delegates_to_existing_workflow(tmp_path, monkeypatch):
    markdown_path = tmp_path / "course.md"
    markdown_path.write_text("# course", encoding="utf-8")
    ui_state_path = tmp_path / "config" / "ui_state.json"
    ui_state_path.parent.mkdir()
    ui_state_path.write_text(json.dumps({"learning_md_path": str(markdown_path)}), encoding="utf-8")
    monkeypatch.setattr(path_context, "UI_STATE_PATH", ui_state_path)
    calls = []

    def fake_download(path, day_key, cookie_mode, cookies_file, download_douyin=True, progress_callback=None):
        calls.append((path, day_key, cookie_mode, cookies_file, download_douyin))
        if progress_callback:
            progress_callback("隔离下载进度")
        return {"results": [{"url": "fixture", "files": ["fixture.mp4"]}]}

    monkeypatch.setattr(actions.download_video, "download_learning_videos", fake_download)
    messages = []
    result = actions.download_current_course(messages.append)

    assert calls == [(markdown_path, "all", "", "", True)]
    assert messages == ["隔离下载进度"]
    assert result["results"][0]["files"] == ["fixture.mp4"]


def test_downloaded_douyin_item_switches_to_local_player(tmp_path, monkeypatch):
    markdown_path = tmp_path / "douyin-course.md"
    video_path = tmp_path / "downloads" / "douyin-local.mp4"
    markdown_path.write_text("# douyin course", encoding="utf-8")
    video_path.parent.mkdir()
    video_path.write_bytes(b"isolated-local-douyin-video")
    ui_state_path = tmp_path / "config" / "ui_state.json"
    ui_state_path.parent.mkdir()
    ui_state_path.write_text(json.dumps({"learning_md_path": str(markdown_path)}), encoding="utf-8")
    monkeypatch.setattr(path_context, "UI_STATE_PATH", ui_state_path)
    item = {
        "id": "douyin-1",
        "title": "抖音本地视频",
        "url": "https://www.douyin.com/video/1234567890",
        "files": [str(video_path)],
    }
    monkeypatch.setattr(actions.course_view, "get_learning_course", lambda _path, sync=False: {"items": [item]})

    class FakePlayback:
        opened = None

        def open_player(self, markdown, selected, video, open_browser=False):
            self.opened = (markdown, selected, video, open_browser)
            return "http://127.0.0.1/player"

    playback = FakePlayback()
    result = actions.open_course_item("douyin-1", playback)

    assert result["video_path"] == str(video_path)
    assert "online" not in result
    assert playback.opened == (markdown_path, item, video_path, False)


def test_legacy_course_recovery_keeps_douyin_download_enabled(tmp_path, monkeypatch):
    markdown_path = tmp_path / "legacy-douyin.md"
    markdown_path.write_text("# legacy douyin", encoding="utf-8")
    ui_state_path = tmp_path / "config" / "ui_state.json"
    ui_state_path.parent.mkdir()
    ui_state_path.write_text(json.dumps({"learning_md_path": str(markdown_path)}), encoding="utf-8")
    monkeypatch.setattr(path_context, "UI_STATE_PATH", ui_state_path)
    monkeypatch.setattr(
        actions.course_view,
        "get_learning_course",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(FileNotFoundError("missing cache")),
    )
    calls = []

    def fake_download(path, day_key, cookie_mode, cookies_file, download_douyin=False, progress_callback=None):
        calls.append((path, day_key, cookie_mode, cookies_file, download_douyin, progress_callback))
        return {"ok": True, "downloaded_count": 1}

    monkeypatch.setattr(actions.download_video, "download_learning_videos", fake_download)

    result = actions.open_course_item("douyin-legacy", object())

    assert result == {"ok": True, "downloaded_count": 1}
    assert calls == [(markdown_path, "all", "", "", True, None)]


def test_save_profile_preserves_other_ui_state(tmp_path, monkeypatch):
    ui_state_path = tmp_path / "config" / "ui_state.json"
    ui_state_path.parent.mkdir()
    ui_state_path.write_text(json.dumps({"learning_md_path": "kept.md", "theme": "pink"}), encoding="utf-8")
    monkeypatch.setattr(path_context, "UI_STATE_PATH", ui_state_path)
    monkeypatch.setattr(
        actions.cloud_profile,
        "bind_and_sync",
        lambda student_name, school_name, recovery_code="": {
            "created": True,
            "recovery_code": "SC-TEST-RESTORE",
            "updated_at": "2026-10-12T18:00:00+08:00",
            "restored_course_count": 0,
        },
    )

    result = actions.save_profile(" 测试学生 ", " 测试学校 ")

    saved = json.loads(ui_state_path.read_text(encoding="utf-8"))
    assert result == {
        "student_name": "测试学生",
        "school_name": "测试学校",
        "created": True,
        "recovery_code": "SC-TEST-RESTORE",
        "updated_at": "2026-10-12T18:00:00+08:00",
        "restored_course_count": 0,
    }
    assert saved["learning_md_path"] == "kept.md"
    assert saved["theme"] == "pink"
    assert saved["student_profile_completed"] is True
    assert saved["cloud_recovery_code"] == "SC-TEST-RESTORE"
    assert saved["cloud_profile_updated_at"] == "2026-10-12T18:00:00+08:00"


def test_save_profile_keeps_local_learning_available_when_cloud_is_offline(tmp_path, monkeypatch):
    ui_state_path = tmp_path / "config" / "ui_state.json"
    monkeypatch.setattr(path_context, "UI_STATE_PATH", ui_state_path)
    monkeypatch.setattr(
        actions.cloud_profile,
        "bind_and_sync",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(ConnectionError("云端暂时不可用")),
    )

    result = actions.save_profile("离线学生", "离线学校")

    saved = json.loads(ui_state_path.read_text(encoding="utf-8"))
    assert result["cloud_pending"] is True
    assert "云端暂时不可用" in result["cloud_message"]
    assert saved["student_profile_completed"] is True
    assert saved["cloud_profile_pending"] is True
    assert saved["student_name"] == "离线学生"


def test_no_video_course_opens_homework_instead_of_failing(tmp_path, monkeypatch):
    markdown_path = tmp_path / "course.md"
    markdown_path.write_text("# no video", encoding="utf-8")
    ui_state_path = tmp_path / "config" / "ui_state.json"
    ui_state_path.parent.mkdir()
    ui_state_path.write_text(json.dumps({"learning_md_path": str(markdown_path)}), encoding="utf-8")
    monkeypatch.setattr(path_context, "UI_STATE_PATH", ui_state_path)
    monkeypatch.setattr(actions.course_view, "get_learning_course", lambda _path, sync=False: {
        "items": [{"id": "task-1", "title": "书面作业", "no_video": True}]
    })

    result = actions.open_course_item("task-1", object())

    assert result == {"title": "书面作业", "homework_only": True, "item_id": "task-1"}


def test_submit_bundle_validation_rejects_real_validation_issues(tmp_path):
    submit_file = tmp_path / "Day01_submit.md"
    submit_file.write_text("有效内容" * 30, encoding="utf-8")

    ready, reason = actions._validate_submit_bundle({
        "submit_markdown": str(submit_file),
        "validation_issues": [{"message": "第 1 题答案未填写"}],
    })

    assert ready is False
    assert "第 1 题答案未填写" in reason
