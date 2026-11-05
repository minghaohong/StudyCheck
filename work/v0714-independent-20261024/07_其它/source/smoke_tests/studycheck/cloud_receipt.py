from __future__ import annotations

import json
from pathlib import Path

from storage import submission_store
from workflows import runtime_context, submit_review


def _save_submission(db_path: Path, submission_id: str, status: str = "self_check_passed") -> None:
    submission_store.save_submission(db_path, {
        "id": submission_id, "student_name": "测试学生", "student_id": "S-001",
        "class_name": "测试班", "school_name": "测试学校", "assignment_name": "隔离作业",
        "source_path": str(db_path.parent / "source"), "zip_path": "", "shared_path": "",
        "package_size": 0, "package_sha256": "", "content_sha256": "x" * 64,
        "status": status, "self_check_json": "{}", "teacher_check_json": "", "teacher_note": "",
        "created_at": "2026-10-05 10:00:00", "updated_at": "2026-10-05 10:00:00",
        "review_upload_json_path": "", "cloud_receipt_json": "", "cloud_status": "",
        "cloud_submitted_at": "",
    })


def test_review_upload_payload_includes_version_and_parent(tmp_path: Path, isolated_runtime) -> None:
    submission_store.init_db(runtime_context.DB_PATH, runtime_context.ensure_dirs)
    source = tmp_path / "day01"
    source.mkdir()
    (source / "answer.md").write_text("答案", encoding="utf-8")
    _save_submission(runtime_context.DB_PATH, "prev-sub-001", "submitted")
    fields = {"student_name": "测试学生", "student_id": "S-001", "class_name": "测试班", "school_name": "测试学校", "assignment_name": "隔离作业", "learning_md_path": ""}
    result = {"passed": True, "status": "passed", "summary": "通过", "issues": [], "submission_version": 2}
    output = submit_review.save_review_outputs("new-sub-002", fields, result, source)
    payload = json.loads(Path(output["upload_json_path"]).read_text(encoding="utf-8"))
    extra = payload["results"][0]["extra"]
    assert extra["submission_version"] == 2
    assert extra["parent_submission_id"] == "prev-sub-001"


def test_cloud_receipt_is_saved(isolated_runtime) -> None:
    submission_store.init_db(runtime_context.DB_PATH, runtime_context.ensure_dirs)
    _save_submission(runtime_context.DB_PATH, "sub-001")
    updated = submit_review.update_local_submission_with_receipt("sub-001", {"receipts": [{
        "submission_id": "sub-001", "status": "received", "version": 1,
        "received_at": "2026-10-05T12:00:00+08:00",
    }]})
    assert updated is not None
    assert updated["status"] == "submitted"
    assert updated["cloud_status"] == "received"
    assert json.loads(updated["cloud_receipt_json"])["version"] == 1


def test_legacy_database_migrates_receipt_columns(isolated_runtime) -> None:
    import sqlite3

    db_path = runtime_context.DB_PATH
    db_path.parent.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(db_path) as conn:
        conn.execute("CREATE TABLE submissions (id TEXT PRIMARY KEY, student_name TEXT NOT NULL, student_id TEXT NOT NULL, class_name TEXT NOT NULL, assignment_name TEXT NOT NULL, source_path TEXT NOT NULL, status TEXT NOT NULL, created_at TEXT NOT NULL, updated_at TEXT NOT NULL)")
    submission_store.init_db(db_path, runtime_context.ensure_dirs)
    with sqlite3.connect(db_path) as conn:
        columns = {row[1] for row in conn.execute("PRAGMA table_info(submissions)")}
    assert {"cloud_receipt_json", "cloud_status", "cloud_submitted_at"} <= columns
