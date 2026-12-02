import json
from pathlib import Path

from web_desktop import actions, state


ROOT = Path(__file__).resolve().parents[2]


def test_task_center_reads_stable_backend_assignment_fields(monkeypatch, tmp_path):
    cache = tmp_path / "assignments.json"
    cache.write_text(json.dumps({"assignments": [{"assignment_id": "a1", "title": "高数", "task_version": 2, "priority": 80, "deadline_at": "2026-10-13T20:00:00+08:00", "estimated_minutes": 35}]}), encoding="utf-8")
    monkeypatch.setattr(state.assignment_sync, "default_cache_path", lambda: cache)
    monkeypatch.setattr(state.path_context, "UI_STATE_PATH", tmp_path / "ui.json")
    monkeypatch.setattr(state.path_context, "DATA_DIR", tmp_path)
    monkeypatch.setattr(state.runtime_context, "DB_PATH", tmp_path / "missing.db")
    result = state.snapshot()
    assert result["assignments"][0] == {"assignment_id": "a1", "title": "高数", "task_version": 2, "priority": 80, "deadline_at": "2026-10-13T20:00:00+08:00", "opens_at": "", "status": "published", "estimated_minutes": 35}


def test_offline_queue_flush_is_bounded_and_stops_on_retryable_error(monkeypatch, tmp_path):
    """发件箱补传：最多处理 limit 条，遇到可重试失败立即停下，不空转。"""
    db = tmp_path / "homework.db"
    # submission_bus / submission_store 都引用同一个 runtime_context 模块对象。
    monkeypatch.setattr(actions.runtime_context, "DB_PATH", db)

    from storage import submission_outbox
    from workflows import submission_bus

    actions.submission_store.init_db(db, lambda: db.parent.mkdir(parents=True, exist_ok=True))

    for index in range(8):
        submission_outbox.enqueue(
            db,
            submission_id=f"s{index}",
            student_id="张三",
            assignment_key="A-1",
            learning_day_key="D1",
            content_sha256=f"hash-{index}",
        )
    # 本地没有对应 submissions 记录时 flush 会直接判为不可重试并中断，这里补上最小记录。
    for index in range(8):
        actions.submission_store.save_submission(db, {
            "id": f"s{index}", "student_name": "张三", "student_id": "张三", "class_name": "一班",
            "school_name": "示例学校", "assignment_name": "第一次作业", "source_path": "",
            "zip_path": "", "shared_path": "", "package_size": 0, "package_sha256": "",
            "content_sha256": f"hash-{index}", "status": "cloud_submit_failed",
            "self_check_json": "{}", "teacher_check_json": "", "teacher_note": "",
            "created_at": "2026-10-22T01:00:00+00:00", "updated_at": "2026-10-22T01:00:00+00:00",
            "review_upload_json_path": "", "cloud_receipt_json": "", "cloud_status": "",
            "cloud_submitted_at": "",
        })

    called = []
    def fake_send(submission):
        called.append(str(submission.get("id") or ""))
        return {"ok": False, "retryable": True, "error": "offline"}
    monkeypatch.setattr(submission_bus.cloud_submit, "submit_review_result", fake_send)

    result = actions.retry_pending_submissions(limit=3)
    # 第一笔就是可重试失败，按设计立即停止，不再继续打服务器。
    assert called == ["s0"]
    assert result["processed"] == 1
    assert result["ok"] is False

    stats = submission_outbox.stats(db)
    assert stats["failed"] == 1
    assert stats["pending"] == 8


def test_frontend_connects_task_center_queue_feedback_and_focus():
    html = (ROOT / "debug" / "web_ui_probe" / "index.html").read_text(encoding="utf-8")
    script = (ROOT / "debug" / "web_ui_probe" / "app.js").read_text(encoding="utf-8")
    server = (ROOT / "debug" / "web_desktop_app.py").read_text(encoding="utf-8")
    for marker in ("taskCenterList", "smartPlan", "offlineQueueBadge", "flushOfflineQueue"):
        assert f'id="{marker}"' in html
    for marker in ("/api/cloud/retry-pending", "teacher_score", "final_score", "ai_weight_percent", "data-focus-assignment"):
        assert marker in script
    assert "/api/cloud/retry-pending" in server
