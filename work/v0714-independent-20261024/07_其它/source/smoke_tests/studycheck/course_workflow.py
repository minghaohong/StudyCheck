from __future__ import annotations

import json
import sqlite3
import shutil
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from desktop import submit_controller
from desktop.result_controller import ResultController
from desktop_app import HomeworkDesktopApp
from learning import day_submit_store, progress_io, video_items, view_model
from services import video_service
from storage import report_store, runtime_utils, submission_store
from workflows import course_view, download_video, import_md, runtime_context, submit_review


def _sample_markdown() -> Path:
    path = runtime_context.DATA_DIR / "dev_smoke" / "smoke_learning_task.md"
    path.parent.mkdir(parents=True, exist_ok=True)
    content = (
        "# Smoke 学习任务\n\n"
        "课程要求：学生观看 Day01 的学习视频，并完成视频作业。\n\n"
        "Day01\n\n"
        "1. 学习网址：https://www.bilibili.com/video/BV1xx411c7mD\n\n"
        "作业填写项：\n"
        "- 学习总结：写出本视频的核心内容。\n"
        "- 关键步骤：列出你跟做或复现的关键步骤。\n"
        "- 遇到的问题：记录仍不理解的问题。\n\n"
        "自查规则：作业不能为空，必须结合学习视频内容填写。\n"
    )
    path.write_text(content, encoding="utf-8")
    config_path = runtime_context.task_config_path_for_markdown(path)
    config_path.parent.mkdir(parents=True, exist_ok=True)
    content_key = runtime_utils.learning_course_content_key(path.resolve(), submission_store.file_sha256)
    config = {
        "schema_version": 2,
        "generated_by": "dev_smoke",
        "source_policy": runtime_context.LEARNING_TASK_CONFIG_SOURCE_POLICY,
        "source_markdown_path": str(path.resolve()),
        "source_content_key": content_key,
        "course_title": "Smoke 学习任务",
        "subject": "general",
        "homework_dir": "homework",
        "output_files": {"json": "Smoke_学习任务.json", "markdown": "Smoke_学习任务.md"},
        "homework_fields": [
            {"key": "question_learning_summary", "label": "学习总结", "source_text": "学习总结：写出本视频的核心内容。"},
            {"key": "question_key_steps", "label": "关键步骤", "source_text": "关键步骤：列出你跟做或复现的关键步骤。"},
            {"key": "question_unclear_questions", "label": "遇到的问题", "source_text": "遇到的问题：记录仍不理解的问题。"},
        ],
        "deliverables": [],
        "questions": [],
        "red_flags": [{"id": "red_flag_empty_homework", "rule": "作业不能为空", "source_text": "作业不能为空"}],
        "grading_rules": [],
        "status_flow": [],
        "submission_rule": {},
        "student_check_rule": "作业不能为空，必须结合学习视频内容填写。",
        "teacher_review_rule": "",
        "review_requirements_text": "作业不能为空，必须结合学习视频内容填写。",
        "updated_at": runtime_utils.now_text(),
    }
    config_path.write_text(json.dumps(config, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return path.resolve()


def _write_task_config(path: Path, course_title: str) -> None:
    config_path = runtime_context.task_config_path_for_markdown(path)
    config_path.parent.mkdir(parents=True, exist_ok=True)
    content_key = runtime_utils.learning_course_content_key(path.resolve(), submission_store.file_sha256)
    config = {
        "schema_version": 2,
        "generated_by": "dev_smoke",
        "source_policy": runtime_context.LEARNING_TASK_CONFIG_SOURCE_POLICY,
        "source_markdown_path": str(path.resolve()),
        "source_content_key": content_key,
        "course_title": course_title,
        "subject": "general",
        "homework_dir": "homework",
        "output_files": {"json": f"{course_title}.json", "markdown": f"{course_title}.md"},
        "homework_fields": [
            {"key": "question_learning_summary", "label": "学习总结", "source_text": "学习总结：写出本视频的核心内容。"},
        ],
        "deliverables": [],
        "questions": [],
        "red_flags": [{"id": "red_flag_empty_homework", "rule": "作业不能为空", "source_text": "作业不能为空"}],
        "grading_rules": [],
        "status_flow": [],
        "submission_rule": {},
        "student_check_rule": "作业不能为空，必须结合学习视频内容填写。",
        "teacher_review_rule": "",
        "review_requirements_text": "作业不能为空，必须结合学习视频内容填写。",
        "updated_at": runtime_utils.now_text(),
    }
    config_path.write_text(json.dumps(config, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def _sample_link_issue_markdown() -> Path:
    path = runtime_context.DATA_DIR / "dev_smoke" / "smoke_link_issue_task.md"
    path.parent.mkdir(parents=True, exist_ok=True)
    content = (
        "# Smoke 问题链接任务\n\n"
        "Day01\n\n"
        "1. 正常视频：https://www.bilibili.com/video/BV1xx411c7mD\n\n"
        "2. 问题链接：https://www.douyin.com/user/not-a-video\n\n"
        "作业填写项：\n"
        "- 学习总结：写出本视频的核心内容。\n\n"
        "自查规则：作业不能为空，必须结合学习视频内容填写。\n"
    )
    path.write_text(content, encoding="utf-8")
    _write_task_config(path, "Smoke 问题链接任务")
    return path.resolve()


def _sample_cleanup_markdown(case_name: str = "smoke_cleanup_task") -> Path:
    path = runtime_context.DATA_DIR / "dev_smoke" / f"{case_name}.md"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        (
            "# Smoke 提交后清理任务\n\n"
            "Day01\n\n"
            "1. 视频：https://www.bilibili.com/video/BV1day01Smoke\n\n"
            "Day02\n\n"
            "2. 视频：https://www.bilibili.com/video/BV1day02Smoke\n\n"
            "作业填写项：\n"
            "- 学习总结：写出本视频的核心内容。\n"
        ),
        encoding="utf-8",
    )
    _write_task_config(path, f"Smoke 提交后清理任务 {case_name}")
    return path.resolve()


def _seed_local_task_data(task_dir: Path, label: str) -> list[Path]:
    homework_dir = task_dir / "homework"
    attachment_dir = homework_dir / "attachments" / "question_01"
    attachment_dir.mkdir(parents=True, exist_ok=True)
    files = [
        task_dir / f"{label}.mp4",
        homework_dir / "student_work.json",
        homework_dir / "student_work.md",
        attachment_dir / f"{label}.png",
        task_dir / "watch_log.json",
    ]
    for path in files:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(label, encoding="utf-8")
    return files


def _smoke_submit_cleanup_requires_remote_success(monkeypatch: pytest.MonkeyPatch) -> None:
    class ImmediateTaskRunner:
        @staticmethod
        def set_attr(target: object, name: str, value: object) -> None:
            setattr(target, name, value)

        @staticmethod
        def call_soon(callback: object, *args: object, **kwargs: object) -> None:
            callback(*args, **kwargs)  # type: ignore[operator]

    class FakeApp:
        def __init__(self) -> None:
            self.task_runner = ImmediateTaskRunner()
            self.current_result_available = False
            self.view_result_button = None
            self.cleanup_calls: list[tuple[str, str]] = []
            self.cloud_failure_notices: list[str] = []

        def _delete_learning_videos_after_submit(self, markdown_path: str, day_key: str) -> dict[str, object]:
            self.cleanup_calls.append((markdown_path, day_key))
            return {"ok": True, "summary": "隔离清理完成"}

        def show_cloud_failure_notice(self, message: str) -> None:
            self.cloud_failure_notices.append(message)

        def after(self, _delay: int, _callback: object) -> str:
            return "scheduled"

        def __getattr__(self, name: str) -> object:
            if name.startswith(("_set_", "_append_", "_start_", "_stop_", "_finish_", "_show_")):
                return lambda *_args, **_kwargs: None
            if name in {"refresh_current_result_availability", "start_daily_reminder_check"}:
                return lambda *_args, **_kwargs: None
            raise AttributeError(name)

    runtime_context.ensure_dirs()
    submission_store.init_db(runtime_context.DB_PATH, runtime_context.ensure_dirs)

    def run_case(review_passed: bool, remote_result: dict[str, object]) -> dict[str, object]:
        app = FakeApp()
        controller = submit_controller.SubmitController(app)  # type: ignore[arg-type]
        fields = {
            "source_path": str(runtime_context.DATA_DIR),
            "learning_md_path": str(runtime_context.DATA_DIR / "submit-cleanup-smoke.md"),
            "learning_day_key": "__all__",
            "learning_day_label": "全部视频",
            "delete_videos_after_submit": "1",
            "student_name": "Smoke",
            "student_id": "Smoke",
            "class_name": "",
            "school_name": "Smoke",
            "assignment_name": "Smoke",
        }
        review_result = {
            "passed": review_passed,
            "summary": "隔离自查结果",
            "issues": [] if review_passed else ["隔离失败"],
            "suggestions": [],
        }
        cloud_calls: list[dict[str, object]] = []

        with monkeypatch.context() as patch:
            patch.setattr(controller, "_prepare_day_submit_or_defer", lambda *_args: True)
            patch.setattr(
                submit_controller.codex_setup,
                "check_cli",
                lambda: {"ok": True, "command_status": {}, "connection_note": ""},
            )
            patch.setattr(submit_controller.submit_review, "attach_learning_requirements", lambda value: (value, ""))
            patch.setattr(submit_controller.submit_review, "build_review_input_summary", lambda *_args: "隔离输入")
            patch.setattr(
                submit_controller.submit_review,
                "run_student_codex_check",
                lambda *_args, **_kwargs: review_result,
            )
            patch.setattr(
                submit_controller.submit_review,
                "save_review_outputs",
                lambda *_args: {
                    "report_path": runtime_context.REPORTS_DIR / "submit-cleanup-smoke.md",
                    "upload_json_path": runtime_context.REPORTS_DIR / "submit-cleanup-smoke.json",
                },
            )
            def fake_cloud_submit(submission: dict[str, object]) -> dict[str, object]:
                cloud_calls.append(submission)
                return remote_result

            patch.setattr(submit_controller.cloud_submit, "submit_review_result", fake_cloud_submit)
            controller._worker(fields)

        rows = submission_store.list_submissions(runtime_context.DB_PATH)
        current = next(row for row in rows if row.get("assignment_name") == "Smoke")
        return {
            "cleanup_calls": len(app.cleanup_calls),
            "cloud_calls": len(cloud_calls),
            "cloud_failure_notices": len(app.cloud_failure_notices),
            "status": current.get("status"),
            "is_submitted": submission_store.has_submitted_history_for_assignment(
                runtime_context.DB_PATH,
                "Smoke",
                "Smoke",
            ),
        }

    success = run_case(True, {"ok": True, "message": "accepted"})
    skipped = run_case(True, {"ok": False, "skipped": True, "error": "not configured"})
    cloud_failed = run_case(True, {"ok": False, "error": "isolated network failure"})
    self_check_failed = run_case(False, {"ok": True, "message": "must not be called"})

    assert success == {
        "cleanup_calls": 1,
        "cloud_calls": 1,
        "cloud_failure_notices": 0,
        "status": "submitted",
        "is_submitted": True,
    }
    assert skipped == {
        "cleanup_calls": 0,
        "cloud_calls": 1,
        "cloud_failure_notices": 0,
        "status": "cloud_submit_skipped",
        "is_submitted": False,
    }
    assert cloud_failed == {
        "cleanup_calls": 0,
        "cloud_calls": 1,
        "cloud_failure_notices": 1,
        "status": "cloud_submit_failed",
        "is_submitted": False,
    }
    assert self_check_failed == {
        "cleanup_calls": 0,
        "cloud_calls": 0,
        "cloud_failure_notices": 0,
        "status": "self_check_failed",
        "is_submitted": False,
    }


def _smoke_submission_upload_path_survives_database_reload() -> None:
    db_path = runtime_context.DATA_DIR / "upload-path-smoke.db"
    submission_store.init_db(db_path, runtime_context.ensure_dirs)
    expected_path = runtime_context.REPORTS_DIR / "review-results-smoke.json"
    data = {
        "id": "upload-path-smoke",
        "student_name": "Smoke",
        "student_id": "Smoke",
        "class_name": "",
        "school_name": "Smoke",
        "assignment_name": "上传路径持久化测试",
        "source_path": str(runtime_context.DATA_DIR),
        "zip_path": "",
        "shared_path": "",
        "package_size": 0,
        "package_sha256": "",
        "content_sha256": "smoke-hash",
        "status": "self_check_passed",
        "self_check_json": "{}",
        "teacher_check_json": "",
        "teacher_note": "",
        "created_at": "2026-09-01 00:00:00",
        "updated_at": "2026-09-01 00:00:00",
        "review_upload_json_path": str(expected_path),
    }
    submission_store.save_submission(db_path, data)
    loaded = submission_store.get_submission(db_path, data["id"])
    if not loaded or loaded.get("review_upload_json_path") != str(expected_path):
        raise RuntimeError(f"上传 JSON 路径没有持久化：{loaded}")

    legacy_db_path = runtime_context.DATA_DIR / "upload-path-legacy-smoke.db"
    with sqlite3.connect(legacy_db_path) as conn:
        conn.execute(
            """
            CREATE TABLE submissions (
                id TEXT PRIMARY KEY,
                student_name TEXT NOT NULL,
                student_id TEXT NOT NULL,
                class_name TEXT NOT NULL,
                school_name TEXT NOT NULL DEFAULT '',
                assignment_name TEXT NOT NULL,
                source_path TEXT NOT NULL,
                zip_path TEXT,
                shared_path TEXT,
                package_size INTEGER,
                package_sha256 TEXT,
                content_sha256 TEXT,
                status TEXT NOT NULL,
                self_check_json TEXT,
                teacher_check_json TEXT,
                teacher_note TEXT,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """
        )
    submission_store.init_db(legacy_db_path, runtime_context.ensure_dirs)
    with sqlite3.connect(legacy_db_path) as conn:
        columns = {row[1] for row in conn.execute("PRAGMA table_info(submissions)").fetchall()}
    if "review_upload_json_path" not in columns:
        raise RuntimeError("旧版提交数据库没有自动补上上传 JSON 路径字段")


def _smoke_submission_records_are_isolated_by_student() -> None:
    db_path = runtime_context.DATA_DIR / "student-isolation-smoke.db"
    submission_store.init_db(db_path, runtime_context.ensure_dirs)
    source_path = runtime_context.DATA_DIR / "shared-assignment-source"
    source_path.mkdir(parents=True, exist_ok=True)

    def row(submission_id: str, student_id: str, status: str) -> dict[str, object]:
        return {
            "id": submission_id,
            "student_name": student_id,
            "student_id": student_id,
            "class_name": "",
            "school_name": "Smoke",
            "assignment_name": "同一作业",
            "source_path": str(source_path),
            "zip_path": "",
            "shared_path": "",
            "package_size": 0,
            "package_sha256": "",
            "content_sha256": "same-content",
            "status": status,
            "self_check_json": "{}",
            "teacher_check_json": "",
            "teacher_note": "",
            "created_at": "2026-09-01 00:00:00",
            "updated_at": "2026-09-01 00:00:00",
            "review_upload_json_path": "",
        }

    first, first_dedup = submission_store.save_submission_dedup(db_path, row("student-a-first", "学生甲", "submitted"))
    second, second_dedup = submission_store.save_submission_dedup(db_path, row("student-b-first", "学生乙", "cloud_submit_failed"))
    repeated, repeated_dedup = submission_store.save_submission_dedup(db_path, row("student-a-second", "学生甲", "submitted"))

    assert first_dedup is False and second_dedup is False
    assert repeated_dedup is True and repeated["id"] == first["id"]
    rows = submission_store.list_submissions(db_path)
    assert {(item["id"], item["student_id"]) for item in rows} == {
        ("student-a-first", "学生甲"),
        ("student-b-first", "学生乙"),
    }
    assert submission_store.has_submitted_history_for_assignment(db_path, "学生甲", "同一作业")
    assert not submission_store.has_submitted_history_for_assignment(db_path, "学生乙", "同一作业")

    original_db_path = runtime_context.DB_PATH
    runtime_context.DB_PATH = db_path
    try:
        controller = ResultController(SimpleNamespace())
        context = {
            "student_id": "学生甲",
            "assignment_name": "同一作业",
            "source_path": source_path,
        }
        visible = controller.current_rows(context)
    finally:
        runtime_context.DB_PATH = original_db_path
    assert [item["student_id"] for item in visible] == ["学生甲"]


def test_result_all_days_shows_current_course_submissions(
    isolated_runtime: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    course_dir = runtime_context.DOWNLOADS_DIR / "结果测试课程"
    other_course_dir = runtime_context.DOWNLOADS_DIR / "结果测试课程-其他"
    day1 = course_dir / "Day01"
    day2 = course_dir / "Day02"
    other_day = other_course_dir / "Day01"
    for path in (day1, day2, other_day):
        path.mkdir(parents=True)

    db_path = runtime_context.DB_PATH
    submission_store.init_db(db_path, runtime_context.ensure_dirs)

    def save_record(submission_id: str, source_path: Path, *, student_id: str = "学生甲") -> None:
        submission_store.save_submission(
            db_path,
            {
                "id": submission_id,
                "student_name": student_id,
                "student_id": student_id,
                "class_name": "",
                "school_name": "",
                "assignment_name": "结果测试作业",
                "source_path": str(source_path),
                "zip_path": "",
                "shared_path": "",
                "package_size": 0,
                "package_sha256": "",
                "content_sha256": submission_id,
                "status": "cloud_submit_failed",
                "self_check_json": '{"passed": true, "summary": "已完成自查"}',
                "teacher_check_json": "",
                "teacher_note": "",
                "created_at": "2026-09-17 10:00:00",
                "updated_at": "2026-09-17 10:00:00",
                "review_upload_json_path": "",
            },
        )

    save_record("day01", day1)
    save_record("day02", day2)
    save_record("other-course", other_day)
    save_record("other-student", day1, student_id="学生乙")

    class FakeButton:
        def __init__(self) -> None:
            self.state = ""

        def configure(self, *, state: str) -> None:
            self.state = state

    markdown_path = isolated_runtime / "结果测试作业.md"
    course = {
        "download_dir": str(course_dir),
        "items": [
            {"day_key": "day01", "task_dir": str(day1 / "Video001")},
            {"day_key": "day02", "task_dir": str(day2 / "Video002")},
        ],
    }
    monkeypatch.setattr(course_view, "get_learning_course", lambda *_args, **_kwargs: course)

    app = SimpleNamespace(
        _current_learning_md=lambda: markdown_path,
        _current_learning_day_key=lambda: video_items.LEARNING_ALL_DAYS_KEY,
        _current_learning_day_label=lambda: "全部天数",
        _entry_value=lambda _entry: "学生甲",
        _assignment_name_from_path=lambda _path: "结果测试作业",
        student_name=object(),
        view_result_button=FakeButton(),
        retry_cloud_submit_button=FakeButton(),
        current_result_available=False,
    )
    controller = ResultController(app)
    assert controller.refresh_availability()
    context = controller.current_context(show_message=False)
    assert context is not None
    rows = controller.current_rows(context)
    assert {row["id"] for row in rows} == {"day01", "day02"}
    assert "已完成自查" in controller.build_message(context, rows)
    assert app.view_result_button.state == "normal"
    assert app.retry_cloud_submit_button.state == "disabled"

    app._current_learning_day_key = lambda: "day01"
    app._current_learning_day_label = lambda: "第1天"
    assert controller.refresh_availability()
    day_context = controller.current_context(show_message=False)
    assert day_context is not None
    assert [row["id"] for row in controller.current_rows(day_context)] == ["day01"]
    assert app.retry_cloud_submit_button.state == "normal"


def _smoke_cloud_retry_reuses_original_upload_json(monkeypatch: pytest.MonkeyPatch) -> None:
    class ImmediateTaskRunner:
        @staticmethod
        def call_soon(callback: object, *args: object, **kwargs: object) -> None:
            callback(*args, **kwargs)  # type: ignore[operator]

    class FakeApp:
        def __init__(self) -> None:
            self.task_runner = ImmediateTaskRunner()
            self.cleanup_calls: list[tuple[str, str]] = []
            self.info_messages: list[tuple[str, str]] = []

        def _delete_learning_videos_after_submit(self, markdown_path: str, day_key: str) -> dict[str, object]:
            self.cleanup_calls.append((markdown_path, day_key))
            return {"ok": True, "summary": "隔离重试清理完成"}

        def _show_info(self, title: str, message: str) -> None:
            self.info_messages.append((title, message))

        def __getattr__(self, name: str) -> object:
            if name.startswith(("_set_", "_append_", "_finish_")):
                return lambda *_args, **_kwargs: None
            if name == "refresh_current_result_availability":
                return lambda *_args, **_kwargs: None
            raise AttributeError(name)

    runtime_context.ensure_dirs()
    submission_store.init_db(runtime_context.DB_PATH, runtime_context.ensure_dirs)
    upload_path = runtime_context.REPORTS_DIR / "retry-original-upload.json"
    upload_path.write_text(json.dumps({"upload_id": "retry-upload-fixed", "results": []}), encoding="utf-8")
    source_path = runtime_context.DATA_DIR / "retry-source"
    source_path.mkdir(parents=True, exist_ok=True)
    submission_store.save_submission(
        runtime_context.DB_PATH,
        {
            "id": "retry-submission",
            "student_name": "Smoke",
            "student_id": "Smoke",
            "class_name": "",
            "school_name": "Smoke",
            "assignment_name": "重试提交测试",
            "source_path": str(source_path),
            "zip_path": "",
            "shared_path": "",
            "package_size": 0,
            "package_sha256": "",
            "content_sha256": "retry-content",
            "status": "cloud_submit_failed",
            "self_check_json": "{}",
            "teacher_check_json": "",
            "teacher_note": "",
            "created_at": "2026-09-01 00:00:00",
            "updated_at": "2026-09-01 00:00:00",
            "review_upload_json_path": str(upload_path),
        },
    )
    submission = submission_store.get_submission(runtime_context.DB_PATH, "retry-submission")
    if submission is None:
        raise RuntimeError("重试测试提交记录没有保存")
    captured_upload_ids: list[str] = []

    def fake_cloud_submit(row: dict[str, object]) -> dict[str, object]:
        payload = json.loads(Path(str(row["review_upload_json_path"])).read_text(encoding="utf-8"))
        captured_upload_ids.append(str(payload["upload_id"]))
        return {"ok": True, "message": "accepted"}

    with monkeypatch.context() as patch:
        patch.setattr(submit_controller.cloud_submit, "submit_review_result", fake_cloud_submit)
        app = FakeApp()
        submit_controller.SubmitController(app)._retry_worker(
            submission,
            {
                "learning_md_path": str(runtime_context.DATA_DIR / "retry.md"),
                "learning_day_key": "day01",
                "delete_videos_after_submit": "",
            },
        )

    updated = submission_store.get_submission(runtime_context.DB_PATH, "retry-submission")
    if captured_upload_ids != ["retry-upload-fixed"] or not updated or updated.get("status") != "submitted":
        raise RuntimeError(f"重试没有复用原上传 JSON 或状态未更新：ids={captured_upload_ids}, row={updated}")


def _smoke_submitted_day_local_data_cleanup(monkeypatch: pytest.MonkeyPatch) -> None:
    markdown_path = _sample_cleanup_markdown()
    course = import_md.initialize_course(markdown_path)
    items = {str(item.get("day_key")): item for item in course.get("items", [])}
    day01 = items["day01"]
    day02 = items["day02"]
    day01_dir = Path(str(day01["task_dir"]))
    day02_dir = Path(str(day02["task_dir"]))
    day01_files = _seed_local_task_data(day01_dir, "day01")
    day02_files = _seed_local_task_data(day02_dir, "day02")

    submit_dir = day01_dir.parent / "05_submit"
    submit_dir.mkdir(parents=True, exist_ok=True)
    submit_evidence = submit_dir / "Day01_正式提交作业.md"
    submit_evidence.write_text("已提交", encoding="utf-8")
    report_evidence = runtime_context.REPORTS_DIR / "day01_review.md"
    report_evidence.write_text("自查报告", encoding="utf-8")

    progress_path = runtime_context.DATA_DIR / "learning_progress.json"
    progress = progress_io.load_progress(progress_path)
    course_state = progress["courses"][runtime_utils.learning_course_key(markdown_path)]
    for view_item in (day01, day02):
        item = course_state["items"][str(view_item["id"])]
        task_dir = Path(str(view_item["task_dir"]))
        item.update(
            {
                "files": [str(task_dir / f"{view_item['day_key']}.mp4")],
                "completed": True,
                "completed_at": "2026-08-22T10:00:00+08:00",
                "watch_sessions": {"session": {"effective_watch_seconds": 120}},
                "watch_summary": {"effective_watch_seconds": 120, "effective_watch_ratio": 1.0},
                "homework_status": "completed",
                "homework_updated_at": "2026-08-22T10:00:00+08:00",
                "homework_files": {
                    "json": str(task_dir / "homework" / "student_work.json"),
                    "markdown": str(task_dir / "homework" / "student_work.md"),
                },
                "homework_attachment_count": 1,
            }
        )
    progress_io.save_progress(progress_path, progress)

    result = download_video.delete_learning_course_videos(markdown_path, day_key="day01")
    if not result.get("ok"):
        raise RuntimeError(f"提交后清理失败：{result}")
    if result.get("deleted_count", 0) < len(day01_files) + 2:
        raise RuntimeError(f"第 1 天完整文件统计不完整：{result}")
    if day01_dir.parent.exists():
        raise RuntimeError(f"第 1 天任务目录仍有残留：{day01_dir.parent}")
    if any(path.exists() for path in day01_files):
        raise RuntimeError("第 1 天的视频、答案、附件或观看日志仍有残留")
    if not all(path.exists() for path in day02_files):
        raise RuntimeError("清理第 1 天时误删了第 2 天数据")
    if submit_evidence.exists():
        raise RuntimeError("第 1 天正式提交作业文件仍有残留")
    if not report_evidence.exists():
        raise RuntimeError("清理本地作业数据时误删了自查报告")
    if not markdown_path.exists():
        raise RuntimeError("清理本地作业数据时误删了老师原始 md")

    cleaned_progress = progress_io.load_progress(progress_path)
    cleaned_course = cleaned_progress["courses"][runtime_utils.learning_course_key(markdown_path)]
    cleaned_day01 = cleaned_course["items"][str(day01["id"])]
    kept_day02 = cleaned_course["items"][str(day02["id"])]
    if cleaned_day01.get("active") or cleaned_day01.get("completed"):
        raise RuntimeError(f"第 1 天 active/completed 状态没有清空：{cleaned_day01}")
    if cleaned_day01.get("completed_at") or cleaned_day01.get("completion_state_updated_at"):
        raise RuntimeError(f"第 1 天完成时间没有清空：{cleaned_day01}")
    if cleaned_day01.get("watch_sessions") or cleaned_day01.get("watch_summary"):
        raise RuntimeError(f"第 1 天观看状态没有清空：{cleaned_day01}")
    if cleaned_day01.get("files") or cleaned_day01.get("asset_files") or cleaned_day01.get("homework_files"):
        raise RuntimeError(f"第 1 天进度状态没有清空：{cleaned_day01}")
    if cleaned_day01.get("task_dir") or cleaned_day01.get("homework_attachment_count") != 0:
        raise RuntimeError(f"第 1 天本地路径或附件计数没有清空：{cleaned_day01}")
    if cleaned_day01.get("homework_status") != "not_started" or cleaned_day01.get("homework_updated_at") or cleaned_day01.get("homework_state_updated_at"):
        raise RuntimeError(f"第 1 天作业状态没有重置：{cleaned_day01}")
    if cleaned_day01.get("submission_status") != "submitted" or not cleaned_day01.get("local_data_cleaned") or not cleaned_day01.get("local_data_cleaned_at"):
        raise RuntimeError(f"第 1 天已提交并清理标记没有保留：{cleaned_day01}")
    if (
        not kept_day02.get("completed")
        or kept_day02.get("homework_status") != "completed"
        or not kept_day02.get("watch_sessions")
        or not kept_day02.get("homework_files")
        or kept_day02.get("homework_attachment_count") != 1
    ):
        raise RuntimeError(f"清理第 1 天时误改了第 2 天进度：{kept_day02}")

    restored_course = import_md.initialize_course(markdown_path)
    restored_day01 = next((day for day in restored_course.get("days", []) if day.get("key") == "day01"), None)
    if restored_day01 is None or restored_day01.get("total_count") != 0 or restored_day01.get("completed_count") != 0:
        raise RuntimeError(f"重新解析后第 1 天没有保持 0/0：{restored_course.get('days')}")
    if any(item.get("day_key") == "day01" for item in restored_course.get("items", [])):
        raise RuntimeError("重新解析后第 1 天视频任务被重新创建")
    if day01_dir.parent.exists():
        raise RuntimeError("重新解析后第 1 天任务目录被重新创建")
    if not all(path.exists() for path in day02_files):
        raise RuntimeError("重新解析后第 2 天数据发生变化")

    downloaded_urls: list[str] = []

    def fake_download_service(
        _markdown_path: Path,
        *,
        course: dict[str, object],
        markdown_video_items: list[dict[str, object]],
        day_key: str,
        **_kwargs: object,
    ) -> dict[str, object]:
        del course
        downloaded_urls.extend(str(item.get("url") or "") for item in markdown_video_items)
        return {
            "ok": True,
            "results": [],
            "links": list(downloaded_urls),
            "day_key": day_key,
            "summary": "隔离下载完成",
        }

    with monkeypatch.context() as patch:
        patch.setattr(video_service, "download_learning_videos", fake_download_service)
        download_result = download_video.download_learning_videos(
            markdown_path,
            day_key="__all__",
            cookie_mode="",
            cookies_file="",
        )
    if not download_result.get("ok"):
        raise RuntimeError(f"隔离自动下载失败：{download_result}")
    if str(day01.get("url")) in downloaded_urls or str(day02.get("url")) not in downloaded_urls:
        raise RuntimeError(f"自动下载没有排除已清理日期：{downloaded_urls}")
    if day01_dir.parent.exists():
        raise RuntimeError("自动下载重新创建了已清理的 Day01 目录")

    download_video.record_learning_download_results(
        markdown_path,
        {
            "results": [
                {
                    "url": day01.get("url"),
                    "ok": True,
                    "day_key": "day01",
                    "task_dir": str(day01_dir),
                    "files": [str(day01_dir / "unexpected.mp4")],
                }
            ]
        },
    )
    guarded_progress = progress_io.load_progress(progress_path)
    guarded_item = guarded_progress["courses"][runtime_utils.learning_course_key(markdown_path)]["items"][str(day01["id"])]
    if guarded_item.get("active") is not False or guarded_item.get("files") or guarded_item.get("task_dir"):
        raise RuntimeError(f"下载结果重新激活了已清理条目：{guarded_item}")


def _cleanup_course_context(case_name: str) -> tuple[Path, dict[str, dict[str, object]], Path, dict[str, object]]:
    markdown_path = _sample_cleanup_markdown(case_name)
    course = import_md.initialize_course(markdown_path)
    items = {str(item.get("day_key")): item for item in course.get("items", [])}
    progress_path = runtime_context.DATA_DIR / "learning_progress.json"
    progress = progress_io.load_progress(progress_path)
    course_state = progress["courses"][runtime_utils.learning_course_key(markdown_path)]
    return markdown_path, items, progress_path, course_state


def _smoke_reject_all_cleanup_scopes() -> None:
    markdown_path, items, progress_path, _ = _cleanup_course_context("cleanup_reject_all")
    day01_file = _seed_local_task_data(Path(str(items["day01"]["task_dir"])), "reject-day01")[0]
    day02_file = _seed_local_task_data(Path(str(items["day02"]["task_dir"])), "reject-day02")[0]
    before_progress = progress_path.read_bytes()
    expected_error = "提交后清理只支持具体天数，请先选择要提交的日期。"

    for invalid_day in (None, "", "__all__", "all", "全部"):
        result = download_video.delete_learning_course_videos(markdown_path, day_key=invalid_day)
        if result != {"ok": False, "error": expected_error}:
            raise RuntimeError(f"全部视频清理输入没有被拒绝：day={invalid_day!r} result={result}")
        if not day01_file.exists() or not day02_file.exists():
            raise RuntimeError(f"拒绝全部视频清理时删除了文件：day={invalid_day!r}")
        if progress_path.read_bytes() != before_progress:
            raise RuntimeError(f"拒绝全部视频清理时修改了学习进度：day={invalid_day!r}")

    course_dir = Path(str(items["day01"]["task_dir"])).parent.parent
    orphan_day99 = course_dir / "Day99" / "orphan.txt"
    orphan_day99.parent.mkdir(parents=True, exist_ok=True)
    orphan_day99.write_text("不能删除", encoding="utf-8")
    before_unknown_day = progress_path.read_bytes()
    unknown_result = download_video.delete_learning_course_videos(markdown_path, day_key="day99")
    if unknown_result.get("ok") or "没有找到" not in str(unknown_result.get("error") or ""):
        raise RuntimeError(f"不存在的日期没有被拒绝：{unknown_result}")
    if not orphan_day99.exists():
        raise RuntimeError("不存在日期的孤立目录被误删")
    if progress_path.read_bytes() != before_unknown_day:
        raise RuntimeError("拒绝不存在日期时修改了学习进度")

    uninitialized_md = _sample_cleanup_markdown("cleanup_without_progress")
    uninitialized_orphan = (
        video_service.downloads_dir()
        / runtime_utils.safe_filename(uninitialized_md.stem)
        / "Day99"
        / "orphan.txt"
    )
    uninitialized_orphan.parent.mkdir(parents=True, exist_ok=True)
    uninitialized_orphan.write_text("不能删除", encoding="utf-8")
    before_missing_course = progress_path.read_bytes()
    missing_course_result = download_video.delete_learning_course_videos(uninitialized_md, day_key="day99")
    if missing_course_result.get("ok") or "找不到对应学习进度" not in str(missing_course_result.get("error") or ""):
        raise RuntimeError(f"无学习进度的删除请求没有被拒绝：{missing_course_result}")
    if not uninitialized_orphan.exists():
        raise RuntimeError("无学习进度课程的孤立目录被误删")
    if progress_path.read_bytes() != before_missing_course:
        raise RuntimeError("拒绝无学习进度课程时修改了学习进度")


def _smoke_cleanup_error_visible_to_user() -> None:
    class FakeTextVariable:
        def __init__(self) -> None:
            self.value = ""

        def get(self) -> str:
            return self.value

        def set(self, value: str) -> None:
            self.value = value

    class FakeApp:
        def __init__(self) -> None:
            self.learning_error_text = FakeTextVariable()
            self.learning_cleanup_error_signature: tuple[str, ...] = ()
            self.learning_cleanup_error_message = ""
            self.user_logs: list[str] = []
            self.logs: list[str] = []
            self.warnings: list[tuple[str, str]] = []

        def _set_learning_error(self, message: str) -> None:
            self.learning_error_text.set(message)

        def _append_user_log(self, message: str) -> None:
            self.user_logs.append(message)

        def _append_log(self, message: str) -> None:
            self.logs.append(message)

        def _show_warning(self, title: str, message: str) -> None:
            self.warnings.append((title, message))

    fake_app = FakeApp()
    course = {"local_data_cleanup_errors": ["第 1 天清理恢复失败：文件被占用"]}
    shown = HomeworkDesktopApp._show_learning_cleanup_errors(fake_app, course, show_warning=True)  # type: ignore[arg-type]
    if not shown or "文件被占用" not in fake_app.learning_error_text.get():
        raise RuntimeError("清理恢复失败没有显示在页面错误区")
    if len(fake_app.user_logs) != 1 or len(fake_app.warnings) != 1:
        raise RuntimeError("清理恢复失败没有写入用户日志和警告")
    if len(fake_app.logs) != 1:
        raise RuntimeError("清理恢复失败没有写入详细日志")
    HomeworkDesktopApp._show_learning_cleanup_errors(fake_app, course, show_warning=True)  # type: ignore[arg-type]
    if len(fake_app.user_logs) != 1 or len(fake_app.logs) != 1 or len(fake_app.warnings) != 1:
        raise RuntimeError("相同清理错误被重复弹窗")
    HomeworkDesktopApp._show_learning_cleanup_errors(fake_app, {}, show_warning=True)  # type: ignore[arg-type]
    if fake_app.learning_error_text.get():
        raise RuntimeError("清理错误消失后没有清理本功能自己的页面错误")

    HomeworkDesktopApp._show_learning_cleanup_errors(fake_app, course, show_warning=False)  # type: ignore[arg-type]
    fake_app.learning_error_text.set("另一个功能的错误")
    HomeworkDesktopApp._show_learning_cleanup_errors(fake_app, {}, show_warning=True)  # type: ignore[arg-type]
    if fake_app.learning_error_text.get() != "另一个功能的错误":
        raise RuntimeError("清理错误消失时覆盖了其他功能的页面错误")


def _smoke_custom_task_dir_cleanup() -> None:
    markdown_path, items, progress_path, course_state = _cleanup_course_context("cleanup_legacy_dir")
    day01_task_dir = Path(str(items["day01"]["task_dir"]))
    standard_day01_dir = day01_task_dir.parent
    legacy_day01_dir = standard_day01_dir.with_name("LegacyDay01")
    standard_day01_dir.rename(legacy_day01_dir)
    legacy_task_dir = legacy_day01_dir / day01_task_dir.name
    day01_files = _seed_local_task_data(legacy_task_dir, "legacy-day01")
    day02_files = _seed_local_task_data(Path(str(items["day02"]["task_dir"])), "legacy-day02")
    course_state["items"][str(items["day01"]["id"])]["task_dir"] = str(legacy_task_dir)
    progress = progress_io.load_progress(progress_path)
    progress["courses"][runtime_utils.learning_course_key(markdown_path)] = course_state
    progress_io.save_progress(progress_path, progress)
    report_path = runtime_context.REPORTS_DIR / "legacy_day01_review.md"
    report_path.write_text("自查报告", encoding="utf-8")

    result = download_video.delete_learning_course_videos(markdown_path, day_key="day01")
    if not result.get("ok"):
        raise RuntimeError(f"旧版 task_dir 清理失败：{result}")
    deleted_dirs = {str(Path(path)) for path in result.get("deleted_dirs", [])}
    if str(legacy_day01_dir.resolve()) not in deleted_dirs:
        raise RuntimeError(f"实际删除目录列表缺少旧版日期目录：{result}")
    if legacy_day01_dir.exists() or any(path.exists() for path in day01_files):
        raise RuntimeError("旧版日期目录仍有残留")
    if not all(path.exists() for path in day02_files):
        raise RuntimeError("清理旧版日期目录时改动了 Day02")
    if not markdown_path.exists() or not report_path.exists():
        raise RuntimeError("清理旧版日期目录时误删了原始 md 或自查报告")


def _smoke_shared_task_dir_rejected() -> None:
    markdown_path, items, progress_path, course_state = _cleanup_course_context("cleanup_shared_dir")
    course_dir = Path(str(course_state["download_dir"]))
    shared_root = course_dir / "SharedDay"
    day01_task_dir = shared_root / "Video001"
    day02_task_dir = shared_root / "Video002"
    day01_files = _seed_local_task_data(day01_task_dir, "shared-day01")
    day02_files = _seed_local_task_data(day02_task_dir, "shared-day02")
    course_state["items"][str(items["day01"]["id"])]["task_dir"] = str(day01_task_dir)
    course_state["items"][str(items["day02"]["id"])]["task_dir"] = str(day02_task_dir)
    progress = progress_io.load_progress(progress_path)
    progress["courses"][runtime_utils.learning_course_key(markdown_path)] = course_state
    progress_io.save_progress(progress_path, progress)

    result = download_video.delete_learning_course_videos(markdown_path, day_key="day01")
    if result.get("ok"):
        raise RuntimeError(f"共享日期目录没有被拒绝：{result}")
    if not all(path.exists() for path in day01_files + day02_files):
        raise RuntimeError("共享日期目录校验失败后仍删除了文件")
    saved = progress_io.load_progress(progress_path)["courses"][runtime_utils.learning_course_key(markdown_path)]
    saved_day01 = saved["items"][str(items["day01"]["id"])]
    if saved_day01.get("local_data_cleaned") is True:
        raise RuntimeError("共享日期目录校验失败后错误写入 cleaned=true")


def _smoke_pending_save_failure(monkeypatch: pytest.MonkeyPatch) -> None:
    markdown_path, items, progress_path, _ = _cleanup_course_context("cleanup_pending_save_failure")
    day01_files = _seed_local_task_data(Path(str(items["day01"]["task_dir"])), "pending-save-day01")
    original_delete = video_service.delete_learning_course_videos
    delete_calls: list[str] = []

    def tracked_delete(*args: object, **kwargs: object) -> dict[str, object]:
        delete_calls.append("called")
        return original_delete(*args, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(progress_io, "save_progress", lambda *args, **kwargs: (_ for _ in ()).throw(OSError("pending save failed")))
        patch.setattr(video_service, "delete_learning_course_videos", tracked_delete)
        result = download_video.delete_learning_course_videos(markdown_path, day_key="day01")

    if result.get("ok") or "pending save failed" not in str(result.get("error")):
        raise RuntimeError(f"pending 保存失败没有返回明确错误：{result}")
    if delete_calls:
        raise RuntimeError("pending 保存失败后仍调用了文件删除服务")
    if not all(path.exists() for path in day01_files):
        raise RuntimeError("pending 保存失败后删除了 Day01 文件")
    saved = progress_io.load_progress(progress_path)["courses"][runtime_utils.learning_course_key(markdown_path)]
    if saved["items"][str(items["day01"]["id"])].get("local_data_cleaned") is True:
        raise RuntimeError("pending 保存失败后错误写入 cleaned=true")


def _smoke_final_save_failure_and_recovery(monkeypatch: pytest.MonkeyPatch) -> None:
    markdown_path, items, progress_path, _ = _cleanup_course_context("cleanup_final_save_failure")
    day01_dir = Path(str(items["day01"]["task_dir"])).parent
    day02_files = _seed_local_task_data(Path(str(items["day02"]["task_dir"])), "final-save-day02")
    _seed_local_task_data(Path(str(items["day01"]["task_dir"])), "final-save-day01")
    original_save = progress_io.save_progress
    save_calls = 0

    def fail_after_pending(*args: object, **kwargs: object) -> None:
        nonlocal save_calls
        save_calls += 1
        if save_calls >= 2:
            raise OSError("final save failed")
        original_save(*args, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(progress_io, "save_progress", fail_after_pending)
        result = download_video.delete_learning_course_videos(markdown_path, day_key="day01")
        if result.get("ok") or "final save failed" not in str(result.get("error")):
            raise RuntimeError(f"最终状态保存失败没有正确返回：{result}")
        saved = json.loads(progress_path.read_text(encoding="utf-8"))
        saved_day01 = saved["courses"][runtime_utils.learning_course_key(markdown_path)]["items"][str(items["day01"]["id"])]
        if saved_day01.get("local_data_cleanup_pending") is not True or saved_day01.get("local_data_cleaned") is True:
            raise RuntimeError(f"最终状态保存失败后磁盘未保留 pending：{saved_day01}")
        if day01_dir.exists():
            raise RuntimeError("最终状态保存失败后 Day01 物理目录未删除")
        pending_view = import_md.initialize_course(markdown_path)
        if day01_dir.exists() or any(item.get("day_key") == "day01" for item in pending_view.get("items", [])):
            raise RuntimeError("pending 状态重新解析时重建了 Day01")

    recovered_view = import_md.initialize_course(markdown_path)
    recovered_day01 = next(day for day in recovered_view.get("days", []) if day.get("key") == "day01")
    recovered = progress_io.load_progress(progress_path)["courses"][runtime_utils.learning_course_key(markdown_path)]
    recovered_item = recovered["items"][str(items["day01"]["id"])]
    if recovered_item.get("local_data_cleanup_pending") is not None or recovered_item.get("local_data_cleaned") is not True:
        raise RuntimeError(f"pending 自动恢复没有完成最终状态：{recovered_item}")
    if recovered_day01.get("total_count") != 0 or recovered_day01.get("completed_count") != 0:
        raise RuntimeError(f"pending 自动恢复后 Day01 不是 0/0：{recovered_day01}")
    if day01_dir.exists() or not all(path.exists() for path in day02_files):
        raise RuntimeError("pending 自动恢复重建了 Day01 或改动了 Day02")


def _smoke_delete_failure_recovery(monkeypatch: pytest.MonkeyPatch) -> None:
    markdown_path, items, progress_path, _ = _cleanup_course_context("cleanup_delete_failure")
    day01_dir = Path(str(items["day01"]["task_dir"])).parent
    day01_files = _seed_local_task_data(Path(str(items["day01"]["task_dir"])), "delete-failure-day01")
    day02_files = _seed_local_task_data(Path(str(items["day02"]["task_dir"])), "delete-failure-day02")
    original_rmtree = shutil.rmtree
    failed_once = False

    def fail_first_rmtree(path: object, *args: object, **kwargs: object) -> None:
        nonlocal failed_once
        if not failed_once:
            failed_once = True
            raise OSError("injected rmtree failure")
        original_rmtree(path, *args, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(video_service.shutil, "rmtree", fail_first_rmtree)
        result = download_video.delete_learning_course_videos(markdown_path, day_key="day01")
    if result.get("ok") or "injected rmtree failure" not in str(result):
        raise RuntimeError(f"目录删除失败没有准确返回：{result}")
    pending = progress_io.load_progress(progress_path)["courses"][runtime_utils.learning_course_key(markdown_path)]
    pending_item = pending["items"][str(items["day01"]["id"])]
    if pending_item.get("local_data_cleanup_pending") is not True or pending_item.get("local_data_cleaned") is True:
        raise RuntimeError(f"删除失败后没有保留 pending：{pending_item}")
    if not all(path.exists() for path in day01_files + day02_files):
        raise RuntimeError("模拟首次删除失败时文件发生变化")

    recovered_view = import_md.initialize_course(markdown_path)
    recovered_day01 = next(day for day in recovered_view.get("days", []) if day.get("key") == "day01")
    recovered = progress_io.load_progress(progress_path)["courses"][runtime_utils.learning_course_key(markdown_path)]
    recovered_item = recovered["items"][str(items["day01"]["id"])]
    if recovered_item.get("local_data_cleanup_pending") is not None or recovered_item.get("local_data_cleaned") is not True:
        raise RuntimeError(f"删除失败后的自动重试没有完成：{recovered_item}")
    if day01_dir.exists() or recovered_day01.get("total_count") != 0:
        raise RuntimeError("删除失败后的自动重试重建了 Day01 或没有显示 0/0")
    if not all(path.exists() for path in day02_files):
        raise RuntimeError("删除失败后的自动重试改动了 Day02")


def _smoke_cleanup_progress_merge_guards() -> None:
    markdown_path, items, progress_path, _ = _cleanup_course_context("cleanup_progress_merge")
    course_key = runtime_utils.learning_course_key(markdown_path)
    video_id = str(items["day01"]["id"])
    pending_progress = progress_io.load_progress(progress_path)
    pending_item = pending_progress["courses"][course_key]["items"][video_id]
    pending_item.update(
        {
            "active": False,
            "submission_status": "submitted",
            "local_data_cleanup_pending": True,
            "local_data_cleanup_requested_at": "2026-08-25T10:00:00+08:00",
        }
    )
    progress_io.save_progress(progress_path, pending_progress)
    stale_progress = progress_io.load_progress(progress_path)
    stale_item = stale_progress["courses"][course_key]["items"][video_id]
    stale_item.pop("local_data_cleanup_pending", None)
    stale_item.pop("local_data_cleanup_requested_at", None)
    stale_item["active"] = True
    stale_item["title"] = "解析后的新标题"
    progress_io.save_progress(progress_path, stale_progress)
    merged_pending = progress_io.load_progress(progress_path)["courses"][course_key]["items"][video_id]
    if merged_pending.get("local_data_cleanup_pending") is not True or merged_pending.get("active") is not False:
        raise RuntimeError(f"旧副本覆盖了磁盘 pending 状态：{merged_pending}")
    if merged_pending.get("title") != "解析后的新标题":
        raise RuntimeError("pending 合并错误覆盖了解析字段")

    cleaned_progress = progress_io.load_progress(progress_path)
    cleaned_item = cleaned_progress["courses"][course_key]["items"][video_id]
    cleaned_item.update(
        {
            "active": False,
            "completed": False,
            "watch_sessions": {},
            "watch_summary": {},
            "homework_status": "not_started",
            "homework_files": {},
            "homework_attachment_count": 0,
            "submission_status": "submitted",
            "local_data_cleaned": True,
            "local_data_cleaned_at": "2026-08-25T10:01:00+08:00",
            "task_dir": "",
        }
    )
    cleaned_item.pop("local_data_cleanup_pending", None)
    cleaned_item.pop("local_data_cleanup_requested_at", None)
    progress_io.save_progress(progress_path, cleaned_progress)
    stale_after_cleaned = progress_io.load_progress(progress_path)
    stale_item = stale_after_cleaned["courses"][course_key]["items"][video_id]
    stale_item.pop("local_data_cleaned", None)
    stale_item.pop("local_data_cleaned_at", None)
    stale_item.update(
        {
            "active": True,
            "completed": True,
            "watch_sessions": {"old": {"watched_seconds": 99}},
            "watch_summary": {"effective_watch_seconds": 99},
            "homework_status": "completed",
            "homework_files": {"json": "old.json"},
            "homework_attachment_count": 1,
            "title": "再次解析的新标题",
        }
    )
    progress_io.save_progress(progress_path, stale_after_cleaned)
    merged_cleaned = progress_io.load_progress(progress_path)["courses"][course_key]["items"][video_id]
    if merged_cleaned.get("local_data_cleaned") is not True or merged_cleaned.get("active") is not False:
        raise RuntimeError(f"旧副本覆盖了磁盘 cleaned 状态：{merged_cleaned}")
    if merged_cleaned.get("completed") or merged_cleaned.get("watch_sessions") or merged_cleaned.get("homework_files"):
        raise RuntimeError(f"cleaned 条目重新合并了旧学习状态：{merged_cleaned}")
    if merged_cleaned.get("homework_status") != "not_started" or merged_cleaned.get("homework_attachment_count") != 0:
        raise RuntimeError(f"cleaned 条目重新合并了旧作业状态：{merged_cleaned}")
    if merged_cleaned.get("title") != "再次解析的新标题":
        raise RuntimeError("cleaned 合并错误覆盖了解析字段")


def _smoke_non_video_link_excluded_from_codex_scope() -> None:
    markdown_path = _sample_link_issue_markdown()
    import_md.initialize_course(markdown_path)
    download_video.record_learning_download_results(
        markdown_path,
        {
            "results": [
                {
                    "url": "https://www.douyin.com/user/not-a-video",
                    "ok": True,
                    "skipped": True,
                    "inactive": True,
                    "skip_reason": "non_video_direct_link",
                    "detail": "此链接不是具体视频链接，或页面里找不到视频 ID。",
                    "suggestion": "请重新复制可正常打开的抖音作品分享链接。",
                    "files": [],
                }
            ]
        },
    )
    import_md.initialize_course(markdown_path)
    course = course_view.get_learning_course(markdown_path, sync=True)
    inactive_items = [item for item in course.get("items", []) if item.get("inactive_reason") == "non_video_direct_link"]
    active_items = [item for item in course.get("items", []) if item.get("active", True)]
    if len(inactive_items) != 1 or len(active_items) != 1:
        raise RuntimeError(f"问题链接排除状态异常：active={len(active_items)} inactive={len(inactive_items)}")
    submit_result = day_submit_store.regenerate_day_submission(markdown_path, "day01")
    if submit_result.get("video_count") != 1:
        raise RuntimeError(f"正式提交材料不应包含问题链接：{submit_result}")
    audit_scope = submit_review.build_learning_audit_scope(markdown_path, "day01")
    if "应审核视频数量：1" not in audit_scope or "不作为缺交项" not in audit_scope:
        raise RuntimeError(f"Codex 自查范围没有排除问题链接：{audit_scope}")


def _smoke_assignment_name_cleanup() -> None:
    samples = {
        "课程作业(1).md": "课程作业",
        "课程作业（2）.md": "课程作业",
        "课程作业 - 副本.md": "课程作业",
        "课程作业 副本.md": "课程作业",
        "课程作业-copy.md": "课程作业",
    }
    for filename, expected in samples.items():
        actual = runtime_utils.assignment_name_from_markdown_path(Path(filename))
        if actual != expected:
            raise RuntimeError(f"作业名称清理失败：{filename} -> {actual}，期望 {expected}")


def test_course_workflow(isolated_runtime: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    assert isolated_runtime.is_dir()
    _smoke_assignment_name_cleanup()
    _smoke_non_video_link_excluded_from_codex_scope()
    _smoke_reject_all_cleanup_scopes()
    _smoke_cleanup_error_visible_to_user()
    _smoke_custom_task_dir_cleanup()
    _smoke_shared_task_dir_rejected()
    _smoke_pending_save_failure(monkeypatch)
    _smoke_final_save_failure_and_recovery(monkeypatch)
    _smoke_delete_failure_recovery(monkeypatch)
    _smoke_cleanup_progress_merge_guards()
    _smoke_submit_cleanup_requires_remote_success(monkeypatch)
    _smoke_submission_upload_path_survives_database_reload()
    _smoke_submission_records_are_isolated_by_student()
    _smoke_cloud_retry_reuses_original_upload_json(monkeypatch)
    _smoke_submitted_day_local_data_cleanup(monkeypatch)
    runtime_context.ensure_dirs()
    markdown_path = _sample_markdown()
    course = import_md.initialize_course(markdown_path)
    if not isinstance(course, dict) or not course.get("items"):
        raise RuntimeError("课程视图为空")
    progress = progress_io.load_progress(runtime_context.DATA_DIR / "learning_progress.json")
    if not isinstance(progress, dict):
        raise RuntimeError("学习进度读取失败")
    preflight = download_video.preflight(
        {
            "path": str(markdown_path),
            "storage_dir": str(runtime_context.DOWNLOADS_DIR),
            "cookie_mode": "",
            "day_key": "all",
        }
    )
    if not preflight.get("ok"):
        raise RuntimeError(f"下载 preflight 失败：{preflight}")
    item = course["items"][0]
    evidence_text = view_model.evidence_summary_text(item)
    payload = report_store.build_review_result_upload_payload(
        runtime_context.report_context(),
        "smoke",
        {
            "student_name": "Smoke",
            "student_id": "S000",
            "class_name": "SmokeClass",
            "school_name": "SmokeSchool",
            "assignment_name": "SmokeAssignment",
        },
        {"passed": True, "summary": "smoke"},
        markdown_path,
    )
    assert payload.get("batch")
    assert payload.get("results")
    assert evidence_text
