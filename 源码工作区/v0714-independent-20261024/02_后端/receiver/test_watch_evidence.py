# -*- coding: utf-8 -*-
"""摄像头监测服务端（C2 + C4 门禁输入）测试：只依赖标准库 unittest。

    python -m unittest receiver.test_watch_evidence -v
或在 receiver 目录内：
    python -m unittest test_watch_evidence -v

全部造数据，无真实学生信息；照片用最小合法 JPEG 头 + 填充字节合成。
"""
from __future__ import annotations

import base64
import gc
import hashlib
import sqlite3
import sys
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

_HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(_HERE))

import watch_evidence as we  # noqa: E402

STUDENT = "造数据甲"
OTHER = "造数据乙"
SESSION = "sess-watch-1"
JPEG = b"\xff\xd8\xff\xe0" + b"\x00" * 200


def _make_learning_db(data_dir: Path, *, student: str = STUDENT, session: str = SESSION,
                      effective: float = 1200.0) -> Path:
    path = data_dir / "learning_sessions.db"
    # closing：with sqlite3.connect 只提交不关闭连接，须显式 close，
    # 否则连接对象成环、Windows 上删临时目录时仍占着 learning_sessions.db。
    with closing(sqlite3.connect(str(path))) as conn:
        conn.execute(
            "CREATE TABLE IF NOT EXISTS learning_sessions ("
            " session_id TEXT PRIMARY KEY, student_id TEXT NOT NULL,"
            " effective_seconds REAL NOT NULL DEFAULT 0)"
        )
        conn.execute(
            "INSERT INTO learning_sessions (session_id, student_id, effective_seconds)"
            " VALUES (?, ?, ?)",
            (session, student, effective),
        )
        conn.commit()
    return path


def _enable(data_dir: Path) -> None:
    we.save_config(data_dir, {"enabled": True}, actor="test")


class WatchEvidenceTest(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.data_dir = Path(self._tmp.name)
        _make_learning_db(self.data_dir)

    def tearDown(self) -> None:
        # 产品函数（we.*）内部的 with-sqlite 连接同样只提交不关闭、成环后
        # 只靠循环 GC 才释放；先强制收一轮再删目录，否则 Windows 上 WinError 32。
        gc.collect()
        self._tmp.cleanup()

    # -- 配置：默认关 -----------------------------------------------
    def test_default_config_is_disabled(self):
        self.assertFalse(we.load_config(self.data_dir)["enabled"])
        self.assertFalse(we.is_monitoring_enabled(we.load_config(self.data_dir)))

    def test_save_config_validates_before_writing(self):
        with self.assertRaises(ValueError):
            we.save_config(self.data_dir, {"enabled": "yes"}, actor="t")
        self.assertFalse(we.config_path(self.data_dir).exists())
        after = we.save_config(self.data_dir, {"enabled": True, "retention_days": 30},
                               actor="teacher-a", reason="启用试点")
        self.assertTrue(after["enabled"])
        self.assertEqual(after["retention_days"], 30)
        audit = we.last_audit_record(self.data_dir)
        self.assertEqual(audit["actor"], "teacher-a")
        self.assertEqual(audit["changes"]["enabled"]["to"], True)

    def test_per_course_switch(self):
        _enable(self.data_dir)
        cfg = we.load_config(self.data_dir)
        self.assertTrue(we.is_monitoring_enabled(cfg, "course-a"))
        we.save_config(self.data_dir, {"per_course": {"course-a": False}}, actor="t")
        cfg = we.load_config(self.data_dir)
        self.assertFalse(we.is_monitoring_enabled(cfg, "course-a"))
        self.assertTrue(we.is_monitoring_enabled(cfg, "course-b"))

    # -- 同意 --------------------------------------------------------
    def test_consent_grant_and_revoke(self):
        self.assertFalse(we.get_consent(we.db_path(self.data_dir), STUDENT)["granted"])
        got = we.record_consent(we.db_path(self.data_dir), STUDENT, True)
        self.assertTrue(got["granted"])
        self.assertEqual(got["text_version"], we.CONSENT_TEXT_VERSION)
        got = we.record_consent(we.db_path(self.data_dir), STUDENT, False)
        self.assertFalse(got["granted"])
        self.assertTrue(got["revoked_at"])

    # -- 收照片 ------------------------------------------------------
    def _ready(self):
        _enable(self.data_dir)
        we.record_consent(we.db_path(self.data_dir), STUDENT, True)

    def test_store_evidence_happy_path(self):
        self._ready()
        row = we.store_evidence(
            data_dir=self.data_dir, student_id=STUDENT, session_id=SESSION,
            video_key="v1", captured_at="2026-12-07T10:00:00+00:00",
            position_seconds=123.5, jpeg_bytes=JPEG, face_present=True,
        )
        self.assertEqual(row["sha256"], hashlib.sha256(JPEG).hexdigest())
        target = we.evidence_base_dir(self.data_dir) / row["file_path"]
        self.assertTrue(target.is_file())
        self.assertEqual(target.read_bytes(), JPEG)
        rows = we.list_evidence(we.db_path(self.data_dir), student_id=STUDENT)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["position_seconds"], 123.5)
        self.assertEqual(rows[0]["face_present"], 1)

    def test_store_evidence_rejects_when_disabled(self):
        we.record_consent(we.db_path(self.data_dir), STUDENT, True)
        with self.assertRaises(we.WatchEvidenceError) as ctx:
            we.store_evidence(data_dir=self.data_dir, student_id=STUDENT,
                              session_id=SESSION, jpeg_bytes=JPEG)
        self.assertEqual(ctx.exception.code, "MONITORING_DISABLED")
        self.assertEqual(we.list_evidence(we.db_path(self.data_dir)), [])

    def test_store_evidence_rejects_without_consent(self):
        _enable(self.data_dir)
        with self.assertRaises(we.WatchEvidenceError) as ctx:
            we.store_evidence(data_dir=self.data_dir, student_id=STUDENT,
                              session_id=SESSION, jpeg_bytes=JPEG)
        self.assertEqual(ctx.exception.code, "NO_CONSENT")

    def test_store_evidence_rejects_wrong_student(self):
        self._ready()
        we.record_consent(we.db_path(self.data_dir), OTHER, True)
        with self.assertRaises(we.WatchEvidenceError) as ctx:
            we.store_evidence(data_dir=self.data_dir, student_id=OTHER,
                              session_id=SESSION, jpeg_bytes=JPEG)
        self.assertEqual(ctx.exception.code, "FORBIDDEN")

    def test_store_evidence_rejects_unknown_session(self):
        self._ready()
        with self.assertRaises(we.WatchEvidenceError) as ctx:
            we.store_evidence(data_dir=self.data_dir, student_id=STUDENT,
                              session_id="no-such-session", jpeg_bytes=JPEG)
        self.assertEqual(ctx.exception.code, "SESSION_NOT_FOUND")

    def test_store_evidence_rejects_non_jpeg_and_oversize(self):
        self._ready()
        with self.assertRaises(we.WatchEvidenceError) as ctx:
            we.store_evidence(data_dir=self.data_dir, student_id=STUDENT,
                              session_id=SESSION, jpeg_bytes=b"not-a-jpeg")
        self.assertEqual(ctx.exception.code, "INVALID_PAYLOAD")
        with self.assertRaises(we.WatchEvidenceError) as ctx:
            we.store_evidence(data_dir=self.data_dir, student_id=STUDENT,
                              session_id=SESSION,
                              jpeg_bytes=b"\xff\xd8" + b"\x00" * (we.MAX_JPEG_BYTES + 1))
        self.assertEqual(ctx.exception.code, "PAYLOAD_TOO_LARGE")

    # -- 留存清理 ----------------------------------------------------
    def test_purge_expired_keeps_retained_and_recent(self):
        self._ready()
        old = we.store_evidence(
            data_dir=self.data_dir, student_id=STUDENT, session_id=SESSION,
            captured_at="2026-08-01T10:00:00+00:00", jpeg_bytes=JPEG)
        recent = we.store_evidence(
            data_dir=self.data_dir, student_id=STUDENT, session_id=SESSION,
            captured_at="2026-12-07T10:00:00+00:00", jpeg_bytes=JPEG)
        kept = we.store_evidence(
            data_dir=self.data_dir, student_id=STUDENT, session_id=SESSION,
            captured_at="2026-08-01T11:00:00+00:00", jpeg_bytes=JPEG)
        self.assertTrue(we.mark_retained(we.db_path(self.data_dir), kept["id"], True))
        now = 1796630400.0  # 2026-12-07 08:00 UTC（以 datetime 算出，勿手算）
        result = we.purge_expired(data_dir=self.data_dir, retention_days=90, now=now)
        self.assertEqual(result["deleted_rows"], 1)
        self.assertEqual(result["kept_retained"], 1)
        self.assertFalse((we.evidence_base_dir(self.data_dir) / old["file_path"]).exists())
        self.assertTrue((we.evidence_base_dir(self.data_dir) / recent["file_path"]).exists())
        self.assertTrue((we.evidence_base_dir(self.data_dir) / kept["file_path"]).exists())

    # -- C4 门禁输入 -------------------------------------------------
    def test_gate_disabled_counts_everything(self):
        got = we.counted_watch_seconds(data_dir=self.data_dir, session_id=SESSION,
                                       student_id=STUDENT)
        self.assertEqual(got["counted_seconds"], 1200.0)
        self.assertEqual(got["monitoring_state"], "monitoring_off")

    def test_gate_enabled_ok_counts_everything(self):
        _enable(self.data_dir)
        we.record_session_state(we.db_path(self.data_dir), SESSION, STUDENT, "ok")
        got = we.counted_watch_seconds(data_dir=self.data_dir, session_id=SESSION,
                                       student_id=STUDENT)
        self.assertEqual(got["counted_seconds"], 1200.0)
        self.assertEqual(got["monitoring_state"], "ok")

    def test_gate_enabled_no_consent_counts_zero(self):
        _enable(self.data_dir)
        we.record_session_state(we.db_path(self.data_dir), SESSION, STUDENT,
                                "no_consent", "学生未同意")
        got = we.counted_watch_seconds(data_dir=self.data_dir, session_id=SESSION,
                                       student_id=STUDENT)
        self.assertEqual(got["counted_seconds"], 0.0)
        self.assertEqual(got["total_accepted_seconds"], 1200.0)
        self.assertEqual(got["monitoring_state"], "no_consent")

    def test_gate_enabled_old_client_without_state_counts_zero(self):
        # 老客户端从不上报监测状态：开关开着时按偏严规则不计入（不是放行）。
        _enable(self.data_dir)
        got = we.counted_watch_seconds(data_dir=self.data_dir, session_id=SESSION,
                                       student_id=STUDENT)
        self.assertEqual(got["counted_seconds"], 0.0)
        self.assertEqual(got["monitoring_state"], "unknown")

    def test_gate_enabled_exempt_counts_everything(self):
        _enable(self.data_dir)
        django_db = self.data_dir / "django.sqlite3"
        with closing(sqlite3.connect(str(django_db))) as conn:
            conn.execute(
                "CREATE TABLE dashboard_watchexemption ("
                " student_id TEXT NOT NULL, active INTEGER NOT NULL DEFAULT 1)")
            conn.execute(
                "INSERT INTO dashboard_watchexemption (student_id, active) VALUES (?, 1)",
                (STUDENT,))
            conn.commit()
        got = we.counted_watch_seconds(data_dir=self.data_dir, session_id=SESSION,
                                       student_id=STUDENT, django_db=django_db)
        self.assertEqual(got["counted_seconds"], 1200.0)
        self.assertEqual(got["monitoring_state"], "exempt")

    def test_gate_exempt_only_for_matching_student(self):
        _enable(self.data_dir)
        django_db = self.data_dir / "django.sqlite3"
        with closing(sqlite3.connect(str(django_db))) as conn:
            conn.execute(
                "CREATE TABLE dashboard_watchexemption ("
                " student_id TEXT NOT NULL, active INTEGER NOT NULL DEFAULT 1)")
            conn.execute(
                "INSERT INTO dashboard_watchexemption (student_id, active) VALUES (?, 1)",
                (OTHER,))
            conn.commit()
        got = we.counted_watch_seconds(data_dir=self.data_dir, session_id=SESSION,
                                       student_id=STUDENT, django_db=django_db)
        self.assertEqual(got["counted_seconds"], 0.0)


if __name__ == "__main__":
    unittest.main()


# ---------------------------------------------------------------------------
# 业务链路：真起 receiver 服务，走 HTTP 全程（状态 → 同意 → 建会话 →
# 上报状态 → 上传照片 → 门禁输入），再走一条“开关关时拒收”的失败链路。
# ---------------------------------------------------------------------------
import json as _json
import threading as _threading
import urllib.request as _urlopen
import urllib.error as _urlerror


class WatchEvidenceLiveServerTest(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.data_dir = Path(self._tmp.name)
        import receiver_server_current as rsc

        self._rsc = rsc
        config_path = self.data_dir / "config.json"
        config_path.write_text(_json.dumps({
            "host": "127.0.0.1", "port": 0,
            "database_path": str(self.data_dir / "review_results.db"),
            "api_token": "",
        }), encoding="utf-8")
        config = rsc.load_config(config_path)
        rsc.init_db(config.database_path)
        self.server = rsc.ReceiverHTTPServer(("127.0.0.1", 0), rsc.ReceiverHandler)
        self.server.config = config
        self._thread = _threading.Thread(target=self.server.serve_forever, daemon=True)
        self._thread.start()
        self.base = f"http://127.0.0.1:{self.server.server_address[1]}"

    def tearDown(self) -> None:
        self.server.shutdown()
        self.server.server_close()
        self._thread.join(timeout=10)
        # 同上：handler 线程里产品函数攒下的 with-sqlite 循环引用须先收掉，
        # 再删临时目录，否则 Windows 上 WinError 32。
        gc.collect()
        self._tmp.cleanup()

    def _post(self, path: str, payload: dict) -> tuple[int, dict]:
        req = _urlopen.Request(
            self.base + path,
            data=_json.dumps(payload, ensure_ascii=False).encode("utf-8"),
            headers={"Content-Type": "application/json"}, method="POST")
        try:
            with _urlopen.urlopen(req, timeout=10) as resp:
                return resp.status, _json.loads(resp.read().decode("utf-8"))
        except _urlerror.HTTPError as exc:
            return exc.code, _json.loads(exc.read().decode("utf-8"))

    def test_live_chain_status_consent_session_upload_gate(self):
        # 开关默认关：状态拉取看到 enabled=False。
        status, body = self._post("/api/v1/watch-evidence/status", {"student_id": STUDENT})
        self.assertEqual(status, 200)
        self.assertFalse(body["data"]["watch_monitor"]["enabled"])
        # 开关关时上传被拒（403 MONITORING_DISABLED），不写文件。
        status, body = self._post("/api/v1/watch-evidence", {
            "student_id": STUDENT, "session_id": SESSION,
            "jpeg_base64": base64.b64encode(JPEG).decode("ascii")})
        self.assertEqual(status, 403)
        # 开开关 + 同意后，先建一个真实学习会话，再走全程。
        we.save_config(self.data_dir, {"enabled": True}, actor="test")
        status, body = self._post("/api/v1/watch-evidence/consent",
                                  {"student_id": STUDENT, "granted": True})
        self.assertEqual(status, 200)
        self.assertTrue(body["data"]["consent"]["granted"])
        status, body = self._post("/api/learning-sessions", {
            "student_id": STUDENT, "required_seconds": 600, "assignment_key": "a1"})
        self.assertEqual(status, 200, body)
        session_id = body["session_id"]
        status, body = self._post("/api/v1/watch-evidence/state", {
            "student_id": STUDENT, "session_id": session_id,
            "monitoring_state": "camera_unavailable", "detail": "无摄像头"})
        self.assertEqual(status, 200)
        # 门禁输入：开关开 + 摄像头不可用 → 计 0（偏严）。
        gate = we.counted_watch_seconds(data_dir=self.data_dir, session_id=session_id,
                                        student_id=STUDENT)
        self.assertEqual(gate["counted_seconds"], 0.0)
        self.assertEqual(gate["monitoring_state"], "camera_unavailable")
        # 上传一张拍到人脸的照片 → 成功，索引行与文件都在，会话状态变 ok。
        status, body = self._post("/api/v1/watch-evidence", {
            "student_id": STUDENT, "session_id": session_id, "video_key": "v1",
            "captured_at": "2026-12-07T10:00:00+00:00", "position_seconds": 42.0,
            "face_present": True,
            "jpeg_base64": base64.b64encode(JPEG).decode("ascii")})
        self.assertEqual(status, 200, body)
        evidence = body["data"]["evidence"]
        self.assertTrue((we.evidence_base_dir(self.data_dir) / evidence["file_path"]).is_file())
        state = we.get_session_state(we.db_path(self.data_dir), session_id)
        self.assertEqual(state["monitoring_state"], "ok")
        # 撤回同意后再次上传被拒（403 NO_CONSENT）。
        self._post("/api/v1/watch-evidence/consent", {"student_id": STUDENT, "granted": False})
        status, body = self._post("/api/v1/watch-evidence", {
            "student_id": STUDENT, "session_id": session_id,
            "jpeg_base64": base64.b64encode(JPEG).decode("ascii")})
        self.assertEqual(status, 403)
