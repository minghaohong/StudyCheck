"""Isolated protocol smoke test for a multi-video local submission."""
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

from storage import report_store  # noqa: E402
from workflows import cloud_submit, runtime_context  # noqa: E402
from receiver_server import ReceiverConfig, ReceiverHTTPServer, ReceiverHandler, init_db  # noqa: E402
import django  # noqa: E402
django.setup()
from dashboard.progress import _card_evidence  # noqa: E402


def main():
    with tempfile.TemporaryDirectory(prefix="studycheck-video-e2e-", ignore_cleanup_errors=True) as tmp:
        base = Path(tmp)
        source = base / "assignment"
        (source / "05_submit").mkdir(parents=True)
        (source / "01_cards").mkdir()
        (source / "01_cards" / "L001_笔记.md").write_text("L001 作业", encoding="utf-8")
        (source / "01_cards" / "L002_笔记.md").write_text("L002 作业", encoding="utf-8")
        (source / "05_submit" / "Day01_正式提交作业.md").write_text(
            "本次一次性提交 L001 和 L002。", encoding="utf-8"
        )
        ctx = dataclasses.replace(
            runtime_context.report_context(),
            reports_dir=base / "reports",
            student_rules_path=base / "rules.md",
            ensure_dirs=lambda: (base / "reports").mkdir(exist_ok=True),
        )
        meta = {
            "student_id": "e2e-student", "student_name": "端到端测试学生",
            "school_name": "隔离测试学校", "class_name": "测试组",
            "assignment_name": "V11 第1周 自由安排 测试", "submission_version": 1,
        }
        # Review prose only mentions L001; the actual local submission file lists both.
        # This checks whether the protocol carries the complete video list independently.
        check = {"passed": True, "summary": "一次性提交", "evidence": ["已看到 L001 的材料"]}
        payload = report_store.build_review_result_upload_payload(ctx, "batch-two-videos", meta, check, source)
        db = base / "review_results.db"
        init_db(db)
        token = "isolated-test-token"
        config = ReceiverConfig(
            host="127.0.0.1", port=0, database_path=db, api_token=token,
            admin_token=token, auto_close_after_final=False, auto_close_time="10:00",
            auto_close_check_interval_seconds=300,
        )
        server = ReceiverHTTPServer(("127.0.0.1", 0), ReceiverHandler)
        server.config = config
        worker = threading.Thread(target=server.serve_forever, daemon=True)
        worker.start()
        try:
            url = f"http://127.0.0.1:{server.server_address[1]}/api/review-results"
            result = cloud_submit.post_review_results_json(url, payload, token)
            with sqlite3.connect(db) as conn:
                conn.row_factory = sqlite3.Row
                row = conn.execute("SELECT extra_json FROM review_results ORDER BY id DESC LIMIT 1").fetchone()
                submissions = conn.execute("SELECT COUNT(*) FROM submissions").fetchone()[0]
                attachments = conn.execute("SELECT COUNT(*) FROM review_attachments").fetchone()[0]
            conn.close()
            if row is None:
                raise AssertionError(f"Receiver did not persist review result: {result}")
            extra = json.loads(row["extra_json"])
            evidence = extra.get("evidence", {})
            output = {
                "http_ok": result.get("ok"),
                "receiver_response": result,
                "local_cards": ["L001", "L002"],
                "payload_sample_files": payload["results"][0]["extra"]["evidence"]["sample_files"],
                "payload_completed_questions": payload["results"][0]["extra"]["evidence"]["completed_questions"],
                "persisted_review_evidence": evidence.get("review_evidence"),
                "persisted_sample_files": evidence.get("sample_files"),
                "teacher_card_evidence": _card_evidence(row["extra_json"]),
                "submission_rows": submissions,
                "attachment_rows": attachments,
            }
            assert result.get("ok") is True, output
            assert submissions == 1, output
            assert attachments == 0, output
            assert evidence.get("sample_files") == ["05_submit/Day01_正式提交作业.md"], output
            assert evidence.get("completed_questions") == [], output
            assert "L002" not in json.dumps(extra, ensure_ascii=False), output
            assert output["teacher_card_evidence"]["mentioned_card_ids"] == ["L001"], output
            source2 = base / "assignment_only_L001"
            (source2 / "05_submit").mkdir(parents=True)
            (source2 / "01_cards").mkdir()
            (source2 / "01_cards" / "L001_笔记.md").write_text("L001 作业", encoding="utf-8")
            (source2 / "05_submit" / "Day01_正式提交作业.md").write_text("本次只交 L001。", encoding="utf-8")
            check2 = {"passed": True, "summary": "本次只交 L001", "evidence": ["L001 已提交，L002 未提交"]}
            meta2 = dict(meta, student_id="e2e-student-2", student_name="第二测试学生")
            payload2 = report_store.build_review_result_upload_payload(ctx, "batch-one-video", meta2, check2, source2)
            result2 = cloud_submit.post_review_results_json(url, payload2, token)
            with sqlite3.connect(db) as conn2:
                row2 = conn2.execute("SELECT extra_json FROM review_results ORDER BY id DESC LIMIT 1").fetchone()
            conn2.close()
            false_positive = _card_evidence(row2[0])
            output["negative_case"] = {
                "http_ok": result2.get("ok"),
                "local_cards": ["L001"],
                "teacher_card_evidence": false_positive,
            }
            assert result2.get("ok") is True, output
            assert false_positive["mentioned_card_ids"] == ["L001", "L002"], output
            print(json.dumps(output, ensure_ascii=False, indent=2))
        finally:
            server.shutdown()
            server.server_close()
            worker.join(timeout=5)


if __name__ == "__main__":
    main()
