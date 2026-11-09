"""Isolated student submission bundle -> upload JSON -> receiver archive check."""
import dataclasses
import json
import os
import sqlite3
import sys
import tempfile
import threading
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
HANDOFF = ROOT / "work" / "v074-full-audit-20261022" / "StudyCheck_v0.7.4_全量交接_20261022"
sys.path.insert(0, str(HANDOFF / "03_前端"))
sys.path.insert(0, str(HANDOFF / "02_后端" / "receiver"))
sys.path.insert(0, str(Path(__file__).resolve().parent / "homework_web"))
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "homework_web.settings")

import django  # noqa: E402
from learning import day_submit_store  # noqa: E402
from storage import report_store  # noqa: E402
from workflows import cloud_submit, runtime_context  # noqa: E402
from receiver_server import ReceiverConfig, ReceiverHTTPServer, ReceiverHandler, init_db  # noqa: E402

django.setup()
from dashboard.progress import _card_evidence  # noqa: E402


def main():
    with tempfile.TemporaryDirectory(prefix="studycheck-archive-e2e-", ignore_cleanup_errors=True) as tmp:
        base = Path(tmp)
        markdown = base / "V11_自由安排.md"
        markdown.write_text("# V11 第1周 自由安排\n\n按卡号提交。\n", encoding="utf-8")
        day_dir = base / "course" / "Day01"
        day_dir.mkdir(parents=True)
        config = {
            "course_title": "V11 第1周 自由安排",
            "homework_dir": "homework",
            "output_files": {"json": "student_work.json", "markdown": "student_work.md"},
            "homework_fields": [{"key": "answer", "label": "视频作业"}],
        }
        items = {}
        for number in (1, 2):
            task_dir = day_dir / f"L{number:03d}"
            homework_dir = task_dir / "homework"
            homework_dir.mkdir(parents=True)
            (homework_dir / "student_work.json").write_text(
                json.dumps({"answers": {"answer": f"L{number:03d} 的作业答案"}}, ensure_ascii=False),
                encoding="utf-8",
            )
            items[f"video-{number}"] = {
                "id": f"video-{number}", "day_key": "day01", "active": True,
                "index": number, "video_number": number, "title": f"L{number:03d} 视频",
                "task_dir": str(task_dir),
                "watch_summary": {"effective_watch_ratio": 1.0, "max_position_ratio": 1.0},
            }
        course = {"items": items}
        original_course = day_submit_store._course_for_markdown
        original_config = day_submit_store._task_config_for_course
        day_submit_store._course_for_markdown = lambda _path: course
        day_submit_store._task_config_for_course = lambda _path, _course: config
        try:
            bundle = day_submit_store.regenerate_day_submission(markdown, "day01")
        finally:
            day_submit_store._course_for_markdown = original_course
            day_submit_store._task_config_for_course = original_config
        formal_text = Path(bundle["submit_markdown"]).read_text(encoding="utf-8")
        assert "L001" in formal_text and "L002" in formal_text, formal_text
        assert bundle["video_count"] == 2, bundle
        assert not bundle["validation_issues"], bundle["validation_issues"]

        ctx = dataclasses.replace(
            runtime_context.report_context(),
            reports_dir=base / "reports", student_rules_path=base / "rules.md",
            ensure_dirs=lambda: (base / "reports").mkdir(exist_ok=True),
        )
        # Real AI review is nondeterministic; use controlled result to isolate the
        # archive protocol. Production AI review records are audited separately.
        check = {"passed": True, "status": "passed", "summary": "自查通过", "evidence": ["L001 已有作业"]}
        meta = {
            "student_id": "archive-e2e", "student_name": "隔离测试学生",
            "school_name": "隔离测试学校", "class_name": "测试组",
            "assignment_name": "V11 第1周 自由安排", "learning_day_key": "day01",
            "submission_version": 1,
        }
        payload = report_store.build_review_result_upload_payload(
            ctx, "archive-batch", meta, check, day_dir, markdown_path=markdown,
        )
        db = base / "review_results.db"
        init_db(db)
        token = "isolated-token"
        server = ReceiverHTTPServer(("127.0.0.1", 0), ReceiverHandler)
        server.config = ReceiverConfig(
            host="127.0.0.1", port=0, database_path=db, api_token=token,
            admin_token=token, auto_close_after_final=False, auto_close_time="10:00",
            auto_close_check_interval_seconds=300,
        )
        worker = threading.Thread(target=server.serve_forever, daemon=True)
        worker.start()
        try:
            url = f"http://127.0.0.1:{server.server_address[1]}/api/review-results"
            response = cloud_submit.post_review_results_json(url, payload, token)
            with sqlite3.connect(db) as conn:
                row = conn.execute("SELECT extra_json FROM review_results ORDER BY id DESC LIMIT 1").fetchone()
                archived_files = conn.execute("SELECT COUNT(*) FROM review_attachments").fetchone()[0]
            conn.close()
            assert response.get("ok") is True and row, response
            extra = json.loads(row[0])
            evidence = extra.get("evidence") or {}
            result = {
                "formal_submission_has_L001_and_L002": "L001" in formal_text and "L002" in formal_text,
                "formal_submission_path": str(bundle["submit_markdown"]),
                "local_video_count": bundle["video_count"],
                "receiver_accepted_count": response.get("accepted_count"),
                "archive_sample_files": evidence.get("sample_files"),
                "archive_completed_questions": evidence.get("completed_questions"),
                "archive_review_evidence": evidence.get("review_evidence"),
                "archive_attachment_count": archived_files,
                "teacher_mentioned_cards": _card_evidence(row[0])["mentioned_card_ids"],
                "archive_contains_L002": "L002" in json.dumps(extra, ensure_ascii=False),
            }
            assert result["archive_contains_L002"] is False, result
            assert result["teacher_mentioned_cards"] == ["L001"], result
            print(json.dumps(result, ensure_ascii=False, indent=2))
        finally:
            server.shutdown()
            server.server_close()
            worker.join(timeout=5)


if __name__ == "__main__":
    main()
