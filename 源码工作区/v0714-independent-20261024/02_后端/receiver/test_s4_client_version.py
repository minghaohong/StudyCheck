"""S4 测试：客户端版本字段 + 最低版本校验（只提示、不拦截）+ 空闲关闭配置。"""
import gc
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

import timer_store

try:
    import receiver_server as rsl
    import receiver_server_current as rsc
except Exception:
    rsl = None
    rsc = None


@unittest.skipIf(rsl is None, "receiver_server 未就绪")
class ClientVersionTests(unittest.TestCase):
    def test_upgrade_hint(self):
        self.assertTrue(rsl.client_version_upgrade_hint("0.12.0")["upgrade_required"])
        self.assertTrue(rsl.client_version_upgrade_hint("v0.12.0")["upgrade_required"])
        self.assertFalse(rsl.client_version_upgrade_hint("0.12.1")["upgrade_required"])
        self.assertFalse(rsl.client_version_upgrade_hint("0.13.0")["upgrade_required"])
        self.assertFalse(rsl.client_version_upgrade_hint("")["upgrade_required"])
        self.assertFalse(rsl.client_version_upgrade_hint("garbage")["upgrade_required"])
        hint = rsl.client_version_upgrade_hint("0.12.0")
        self.assertEqual(hint["min_client_version"], "0.12.1")
        self.assertIn("0.12.1", hint["upgrade_message"])

    def test_config_defaults(self):
        config = rsl.ReceiverConfig(
            host="127.0.0.1",
            port=8790,
            database_path=Path("x.db"),
            api_token="x", admin_token="y",
            auto_close_after_final=True,
            auto_close_time="10:00",
            auto_close_check_interval_seconds=300,
        )
        self.assertTrue(config.idle_close_enabled)
        self.assertEqual(config.idle_close_minutes, 30.0)
        self.assertEqual(config.idle_close_interval_seconds, 900)

    def test_timer_columns_and_heartbeat(self):
        tmp = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
        tmp.close()
        db = Path(tmp.name)
        try:
            with sqlite3.connect(db) as conn:
                timer_store._ensure_schema(conn)
            conn.close()
            with sqlite3.connect(db) as conn:
                cols = {row[1] for row in conn.execute("PRAGMA table_info(learning_sessions)").fetchall()}
            conn.close()
            self.assertIn("client_version", cols)
            session = timer_store.get_or_create_session(
                db, student_id="甲", required_seconds=3600.0, assignment_key="A15-01")
            timer_store.apply_heartbeat(
                db, session["session_id"], student_id="甲",
                heartbeat_seq=1, client_version="0.12.1")
            with sqlite3.connect(db) as conn:
                conn.row_factory = sqlite3.Row
                hb = conn.execute("SELECT client_version FROM learning_heartbeats LIMIT 1").fetchone()
                self.assertEqual(hb["client_version"], "0.12.1")
            conn.close()
            timer_store.set_session_client_version(db, session["session_id"], "0.13.0")
            with sqlite3.connect(db) as conn:
                conn.row_factory = sqlite3.Row
                sess = conn.execute(
                    "SELECT client_version FROM learning_sessions WHERE session_id = ?",
                    (session["session_id"],)).fetchone()
                self.assertEqual(sess["client_version"], "0.13.0")
            conn.close()
        finally:
            gc.collect()
            db.unlink(missing_ok=True)

    def test_init_db_columns(self):
        tmp = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
        tmp.close()
        db = Path(tmp.name)
        try:
            rsl.init_db(db)
            with sqlite3.connect(db) as conn:
                cols = {row[1] for row in conn.execute("PRAGMA table_info(review_history)").fetchall()}
                self.assertIn("changed_by", cols)
                self.assertIn("change_reason", cols)
                cols = {row[1] for row in conn.execute("PRAGMA table_info(submissions)").fetchall()}
                self.assertIn("client_version", cols)
            conn.close()
        finally:
            gc.collect()
            db.unlink(missing_ok=True)

    def test_validate_payload_passthrough(self):
        payload = {
            "upload_id": "u-s4",
            "source": "test",
            "client_version": "0.12.1",
            "schema_version": rsl.SUPPORTED_SCHEMA_VERSION,
            "batch": {
                "batch_id": "b1",
                "assignment_name": "A",
                "assignment_key": "A",
                "checked_at": "2026-12-10T10:00:00+08:00",
            },
            "results": [{
                "student_id": "1",
                "student_name": "甲",
                "score": 100.0,
                "max_score": 100.0,
                "status": "passed",
            }],
        }
        normalized = rsl.validate_payload(payload)
        self.assertEqual(normalized["client_version"], "0.12.1")

    def test_current_mirror_has_s4(self):
        self.assertTrue(hasattr(rsc, "client_version_upgrade_hint"))
        self.assertTrue(hasattr(rsc, "run_idle_close_loop"))
        self.assertTrue(hasattr(rsc, "MIN_CLIENT_VERSION"))


if __name__ == "__main__":
    unittest.main()
