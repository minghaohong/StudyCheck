"""POST actual-review payloads to an isolated receiver and inspect archive history."""
import copy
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
from workflows import cloud_submit  # noqa: E402
from receiver_server import ReceiverConfig, ReceiverHTTPServer, ReceiverHandler, init_db  # noqa: E402

django.setup()
from dashboard.progress import _card_evidence  # noqa: E402

BASE = Path(__file__).resolve().parent / "variable-card-e2e"


def payload_for(case: str, upload_suffix: str, student: str = "same-student") -> dict:
    payload = json.loads((BASE / case / "upload.json").read_text(encoding="utf-8"))
    payload["upload_id"] = f"variable-{upload_suffix}"
    payload["results"][0]["student_id"] = student
    payload["results"][0]["student_name"] = "同一测试学生" if student == "same-student" else "反例测试学生"
    payload["results"][0]["extra"]["submission_id"] = f"submission-{upload_suffix}"
    payload["results"][0]["extra"]["submission_version"] = 1
    return payload


def main():
    with tempfile.TemporaryDirectory(prefix="studycheck-card-receiver-", ignore_cleanup_errors=True) as tmp:
        db = Path(tmp) / "review_results.db"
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
            cases = [
                ("only_L005", "L005_first", "same-student"),
                ("only_L005", "L005_repeat", "same-student"),
                ("L005_and_L007", "L005_L007", "same-student"),
                ("only_L005_with_L007_unsubmitted", "negative_L007", "negative-student"),
            ]
            receipts = []
            for case, suffix, student in cases:
                payload = payload_for(case, suffix, student)
                response = cloud_submit.post_review_results_json(url, payload, token)
                assert response.get("ok"), {"case": case, "response": response}
                receipts.append({"case": case, "accepted": response.get("accepted_count"), "duplicate": response.get("duplicate_count")})
            with sqlite3.connect(db) as conn:
                conn.row_factory = sqlite3.Row
                latest = conn.execute("SELECT extra_json FROM review_results WHERE student_id='same-student'").fetchall()
                uploads = conn.execute("SELECT upload_id, payload_json FROM review_uploads ORDER BY created_at, upload_id").fetchall()
                submissions = conn.execute("SELECT submission_id, version FROM submissions WHERE student_id='same-student' ORDER BY version").fetchall()
                negative = conn.execute("SELECT extra_json FROM review_results WHERE student_id='negative-student'").fetchone()
            conn.close()
            result = {
                "receipts": receipts,
                "submission_versions": [dict(row) for row in submissions],
                "review_result_rows": len(latest),
                "negative_case_expected_cards": ["L005"],
                "negative_case_extracted_cards": _card_evidence(negative["extra_json"])["mentioned_card_ids"],
                "latest_review_cards": [_card_evidence(row["extra_json"])["mentioned_card_ids"] for row in latest],
                "upload_history_cards": [
                    {"upload_id": row["upload_id"], "cards": _card_evidence(json.dumps(
                        json.loads(row["payload_json"])["results"][0]["extra"], ensure_ascii=False,
                    ))["mentioned_card_ids"]}
                    for row in uploads
                ],
            }
            assert len(submissions) == 3, result
            assert len(latest) == 1, result
            assert result["latest_review_cards"] == [["L005", "L007"]], result
            assert result["negative_case_extracted_cards"] == ["L005", "L007"], result
            print(json.dumps(result, ensure_ascii=False, indent=2))
        finally:
            server.shutdown()
            server.server_close()
            worker.join(timeout=5)


if __name__ == "__main__":
    main()
