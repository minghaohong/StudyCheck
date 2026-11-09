"""同一路径导入更新后的 MD，旧答题留档且新作业不继承。"""
from __future__ import annotations

import sys

from tests._layout import client_root

CLIENT_ROOT = client_root()
if str(CLIENT_ROOT) not in sys.path:
    sys.path.insert(0, str(CLIENT_ROOT))

from learning import progress_io  # noqa: E402
from storage import runtime_utils  # noqa: E402
from workflows import course_view, import_md  # noqa: E402


def test_replacing_md_at_same_path_archives_old_answers(tmp_path, monkeypatch):
    md = tmp_path / "lesson.md"
    md.write_text("# 第一版\n", encoding="utf-8")
    path = tmp_path / "progress.json"
    monkeypatch.setattr(import_md, "LEARNING_PROGRESS_PATH", path)
    monkeypatch.setattr(import_md.course_view, "effective_video_items", lambda *_: [{"url": "https://example.com/1"}])
    monkeypatch.setattr(import_md.video_service, "downloads_dir", lambda: tmp_path / "downloads")

    import_md._ensure_course_progress_from_config(md, {"course_title": "第一版"})
    key = runtime_utils.learning_course_key(md)
    progress = progress_io.load_progress(path)
    old_course = progress["courses"][key]
    old_course["items"][runtime_utils.learning_video_id("https://example.com/1")]["homework_status"] = "saved"
    old_course["items"][runtime_utils.learning_video_id("https://example.com/1")]["completed"] = True
    progress_io.save_progress(path, progress)

    md.write_text("# 第二版，题目和答案已变化\n", encoding="utf-8")
    import_md._ensure_course_progress_from_config(md, {"course_title": "第二版"})
    courses = progress_io.load_progress(path)["courses"]
    assert courses[key]["title"] == "第二版"
    assert courses[key]["download_dir"] != old_course["download_dir"]
    assert courses[key]["items"][runtime_utils.learning_video_id("https://example.com/1")].get("homework_status") != "saved"
    assert courses[key]["items"][runtime_utils.learning_video_id("https://example.com/1")]["completed"] is False
    archived = [course for archive_key, course in courses.items() if archive_key.startswith(key + "__archived__")]
    assert len(archived) == 1
    assert archived[0]["items"][runtime_utils.learning_video_id("https://example.com/1")]["homework_status"] == "saved"


def test_course_view_entry_also_isolates_replaced_md(tmp_path, monkeypatch):
    md = tmp_path / "lesson.md"
    md.write_text("first", encoding="utf-8")
    path = tmp_path / "progress.json"
    monkeypatch.setattr(course_view, "LEARNING_PROGRESS_PATH", path)
    monkeypatch.setattr(course_view, "effective_video_items", lambda *_: [{"url": "https://example.com/1"}])
    monkeypatch.setattr(course_view.video_service, "downloads_dir", lambda: tmp_path / "downloads")
    course_view._ensure_course_progress(md, {"course_title": "课程"})
    key = runtime_utils.learning_course_key(md)
    progress = progress_io.load_progress(path)
    progress["courses"][key]["items"][runtime_utils.learning_video_id("https://example.com/1")]["completed"] = True
    progress_io.save_progress(path, progress)
    md.write_text("second, different homework", encoding="utf-8")
    course_view._ensure_course_progress(md, {"course_title": "课程"})
    courses = progress_io.load_progress(path)["courses"]
    assert courses[key]["items"][runtime_utils.learning_video_id("https://example.com/1")]["completed"] is False
    assert any(name.startswith(key + "__archived__") for name in courses)
