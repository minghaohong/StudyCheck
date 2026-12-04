"""H1 按时率真实数据源只读聚合测试。

全部数据在临时目录里现造：虚构姓名、虚构学校、虚构作业、虚构 BV 号，
不接触任何真实学生数据，也不写生产库。只读连接以 mode=ro 打开。
"""

from __future__ import annotations

import hashlib
import json
import sqlite3
import tempfile
from contextlib import contextmanager
from datetime import datetime, timezone as dt_timezone
from pathlib import Path

from django.test import SimpleTestCase

from dashboard.on_time_readonly import (
    ReadonlySnapshot,
    approved_grant,
    load_lineage,
    mark_name_collisions,
    required_episodes,
    submission_by_name_title,
    watch_summary,
)
from dashboard.selectors import is_on_time


def _epoch(day: int) -> float:
    return datetime(2026, 12, day, 12, 0, tzinfo=dt_timezone.utc).timestamp()


def _iso(day: int) -> str:
    return datetime(2026, 12, day, 12, 0, tzinfo=dt_timezone.utc).isoformat().replace("+00:00", "Z")


class _TempSources:
    """在临时目录造三份最小可运行的虚构数据源。"""

    def __init__(self, root: Path):
        self.root = root
        self.review_db = root / "review_results.sqlite3"
        self.learning_db = root / "learning_sessions.db"
        self.lineage_path = root / "personal_episode_lineage.json"
        self._init_review()
        self._init_learning()
        self._write_lineage({"schema": 1, "students": []})

    @staticmethod
    @contextmanager
    def connect(path: Path):
        """显式关闭连接：Windows 上未关闭会让临时目录清理失败。"""
        conn = sqlite3.connect(str(path))
        try:
            yield conn
            conn.commit()
        finally:
            conn.close()

    def _init_review(self) -> None:
        with self.connect(self.review_db) as conn:
            conn.execute("""
                CREATE TABLE review_results (
                    student_name TEXT, school_name TEXT, assignment_name TEXT,
                    assignment_key TEXT, checked_at TEXT, updated_at TEXT, created_at TEXT
                )
            """)
            conn.execute("""
                CREATE TABLE answer_window_requests (
                    request_id TEXT, student_name TEXT, school_name TEXT,
                    status TEXT, grant_state TEXT,
                    grant_started_at REAL, grant_expires_at REAL
                )
            """)

    def _init_learning(self) -> None:
        with self.connect(self.learning_db) as conn:
            conn.execute("""
                CREATE TABLE learning_sessions (
                    session_id TEXT, student_id TEXT, assignment_key TEXT,
                    required_seconds REAL, effective_seconds REAL
                )
            """)
            conn.execute("""
                CREATE TABLE learning_heartbeats (
                    session_id TEXT, video_key TEXT, position_seconds REAL, accepted INTEGER
                )
            """)

    def add_grant(self, name: str, school: str, start: float, expires: float,
                  *, status: str = "approved", state: str = "active", request_id: str = "req-1") -> None:
        with self.connect(self.review_db) as conn:
            conn.execute(
                "INSERT INTO answer_window_requests VALUES (?,?,?,?,?,?,?)",
                (request_id, name, school, status, state, start, expires),
            )

    def add_submission(self, name: str, school: str, title: str, checked: str,
                       *, key: str = "forbidden-assignment-key") -> None:
        with self.connect(self.review_db) as conn:
            conn.execute(
                "INSERT INTO review_results VALUES (?,?,?,?,?,?,?)",
                (name, school, title, key, checked, "", ""),
            )

    def add_session(self, session_id: str, name: str, effective: float,
                    *, required: float = 999, key: str = "forbidden-assignment-key") -> None:
        with self.connect(self.learning_db) as conn:
            conn.execute(
                "INSERT INTO learning_sessions VALUES (?,?,?,?,?)",
                (session_id, name, key, required, effective),
            )

    def add_heartbeat(self, session_id: str, video_key: str, position: float, accepted: int) -> None:
        with self.connect(self.learning_db) as conn:
            conn.execute(
                "INSERT INTO learning_heartbeats VALUES (?,?,?,?)",
                (session_id, video_key, position, accepted),
            )

    def _write_lineage(self, data: dict) -> None:
        self.lineage_path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")

    def set_lineage(self, episodes: list[dict], *, name: str = "虚构学生甲",
                    school: str = "虚构学校A", lineage_id: str = "L-1") -> None:
        self._write_lineage({
            "schema": 1,
            "students": [{
                "name": name, "school": school, "lineage_id": lineage_id,
                "episodes": episodes,
            }],
        })

    @staticmethod
    def digest(path: Path) -> str:
        h = hashlib.sha256()
        h.update(path.read_bytes())
        return h.hexdigest()


class GrantWindowTests(SimpleTestCase):
    """grant 窗口内提交算按时、窗口外不算；extension_due_at 不再参与。"""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.src = _TempSources(Path(self.tmp.name))

    def tearDown(self):
        self.tmp.cleanup()

    def test_submission_inside_grant_window_is_on_time(self):
        self.src.add_grant("虚构学生甲", "虚构学校A", _epoch(4), _epoch(6))
        submitted = _iso(5)
        result = approved_grant(self.src.review_db, student_name="虚构学生甲", submitted_at=submitted)
        self.assertFalse(result["needs_manual_match"])
        self.assertIsNotNone(result["grant"])
        self.assertTrue(is_on_time(
            submitted, _iso(3),
            grant=result["grant"],
            video_progress={"effective_watch_ratio": 1.0, "max_position_ratio": 1.0},
        ))

    def test_submission_outside_grant_window_is_not_on_time(self):
        self.src.add_grant("虚构学生甲", "虚构学校A", _epoch(4), _epoch(6))
        submitted = _iso(7)   # 补时已过期
        result = approved_grant(self.src.review_db, student_name="虚构学生甲", submitted_at=submitted)
        self.assertIsNone(result["grant"])   # 窗口外不授予延期
        self.assertFalse(is_on_time(
            submitted, _iso(3),
            grant=result["grant"],
            video_progress={"effective_watch_ratio": 1.0, "max_position_ratio": 1.0},
        ))

    def test_pending_or_expired_grant_does_not_extend(self):
        for state in ("pending", "expired"):
            with self.subTest(state=state):
                self.src.add_grant("虚构学生甲", "虚构学校A", _epoch(4), _epoch(6),
                                   state=state, request_id=f"req-{state}")
                result = approved_grant(self.src.review_db, student_name="虚构学生甲", submitted_at=_iso(5))
                self.assertIsNone(result["grant"])


class WatchSummaryTests(SimpleTestCase):
    """分母来自谱系时长；accepted=1；required_seconds 禁用；除零防护。"""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.src = _TempSources(Path(self.tmp.name))

    def tearDown(self):
        self.tmp.cleanup()

    def test_position_only_from_accepted_heartbeats(self):
        self.src.set_lineage([{"key": "BVTEST001:P1", "duration_seconds": 100.0}])
        self.src.add_session("s1", "虚构学生甲", effective=90.0, required=0)
        # position_seconds 是秒数：片长 100 秒，accepted=1 的位置 92 秒 → 0.92。
        self.src.add_heartbeat("s1", "BVTEST001:P1", 99.0, accepted=0)
        self.src.add_heartbeat("s1", "BVTEST001:P1", 92.0, accepted=1)
        summary = watch_summary(
            learning_db=self.src.learning_db, lineage=load_lineage(self.src.lineage_path),
            student_name="虚构学生甲", assignment_title="虚构作业一",
        )
        self.assertEqual(summary["effective_watch_ratio"], 0.9)     # 90 / 100（谱系时长）
        self.assertAlmostEqual(summary["max_position_ratio"], 0.92)  # 只认 accepted=1

    def test_zero_denominator_is_guarded_without_required_seconds_fallback(self):
        # required_seconds=999 是作答窗口，不能拿来当片长；谱系时长为 0 → 不除零。
        self.src.set_lineage([{"key": "BVTEST002:P1", "duration_seconds": 0}])
        self.src.add_session("s2", "虚构学生甲", effective=50.0, required=999)
        self.src.add_heartbeat("s2", "BVTEST002:P1", 95.0, accepted=1)
        summary = watch_summary(
            learning_db=self.src.learning_db, lineage=load_lineage(self.src.lineage_path),
            student_name="虚构学生甲",
        )
        self.assertIsNone(summary["effective_watch_ratio"])
        self.assertIsNone(summary["max_position_ratio"])
        self.assertEqual(summary["unusable_episodes"], ["BVTEST002:P1"])

    def test_missing_duration_key_also_guarded(self):
        self.src.set_lineage([{"key": "BVTEST003:P1"}])  # 谱系没有时长字段
        self.src.add_session("s3", "虚构学生甲", effective=50.0)
        summary = watch_summary(
            learning_db=self.src.learning_db, lineage=load_lineage(self.src.lineage_path),
            student_name="虚构学生甲",
        )
        self.assertIsNone(summary["effective_watch_ratio"])
        self.assertEqual(summary["unusable_episodes"], ["BVTEST003:P1"])

    def test_readonly_connections_do_not_modify_files(self):
        self.src.set_lineage([{"key": "BVTEST004:P1", "duration_seconds": 60}])
        self.src.add_session("s4", "虚构学生甲", effective=60.0)
        before = (self.src.digest(self.src.review_db), self.src.digest(self.src.learning_db),
                  self.src.digest(self.src.lineage_path))
        watch_summary(learning_db=self.src.learning_db, lineage=load_lineage(self.src.lineage_path),
                      student_name="虚构学生甲")
        approved_grant(self.src.review_db, student_name="虚构学生甲")
        submission_by_name_title(self.src.review_db, student_name="虚构学生甲", assignment_title="虚构作业一")
        after = (self.src.digest(self.src.review_db), self.src.digest(self.src.learning_db),
                 self.src.digest(self.src.lineage_path))
        self.assertEqual(before, after)


class NameCollisionTests(SimpleTestCase):
    """同名撞车必须标记待人工核，不静默合并、不任选一条。"""

    def test_mark_name_collisions_by_school(self):
        collisions, needs_manual = mark_name_collisions([
            {"student_name": "虚构同名", "school_name": "虚构学校A"},
            {"student_name": "虚构同名", "school_name": "虚构学校B"},
        ])
        self.assertTrue(needs_manual)
        self.assertEqual(collisions[0]["student_name"], "虚构同名")
        self.assertEqual(collisions[0]["schools"], ["虚构学校A", "虚构学校B"])

    def test_grant_lookup_flags_collision_without_picking_one(self):
        with tempfile.TemporaryDirectory() as folder:
            src = _TempSources(Path(folder))
            src.add_grant("虚构同名", "虚构学校A", _epoch(4), _epoch(6), request_id="r1")
            src.add_grant("虚构同名", "虚构学校B", _epoch(4), _epoch(6), request_id="r2")
            result = approved_grant(src.review_db, student_name="虚构同名", submitted_at=_iso(5))
            self.assertTrue(result["needs_manual_match"])
            self.assertIsNone(result["grant"])
            self.assertEqual(len(result["collisions"]), 1)

    def test_lineage_lookup_flags_collision(self):
        lineage = {"schema": 1, "students": [
            {"name": "虚构同名", "school": "虚构学校A", "lineage_id": "L1", "episodes": []},
            {"name": "虚构同名", "school": "虚构学校B", "lineage_id": "L2", "episodes": []},
        ]}
        result = required_episodes(lineage, student_name="虚构同名")
        self.assertTrue(result["needs_manual_match"])
        self.assertEqual(result["episodes"], [])


class SubmissionByTitleTests(SimpleTestCase):
    """按姓名 + 标题取服务端接收时间，不返回 assignment_key。"""

    def test_lookup_by_name_and_title(self):
        with tempfile.TemporaryDirectory() as folder:
            src = _TempSources(Path(folder))
            src.add_submission("虚构学生甲", "虚构学校A", "虚构作业一", _iso(5))
            result = submission_by_name_title(
                src.review_db, student_name="虚构学生甲", assignment_title="虚构作业一"
            )
            self.assertFalse(result["needs_manual_match"])
            self.assertEqual(result["submission"]["received_at"], _iso(5))
            self.assertNotIn("assignment_key", result["submission"])

    def test_wrong_title_returns_none(self):
        with tempfile.TemporaryDirectory() as folder:
            src = _TempSources(Path(folder))
            src.add_submission("虚构学生甲", "虚构学校A", "虚构作业一", _iso(5))
            result = submission_by_name_title(
                src.review_db, student_name="虚构学生甲", assignment_title="虚构作业二"
            )
            self.assertIsNone(result["submission"])


class ReadonlySnapshotTests(SimpleTestCase):
    """内存快照：一次读库、多次查询；结果与逐条直连一致；全程只读。"""

    def _build(self, src: _TempSources) -> ReadonlySnapshot:
        return ReadonlySnapshot(src.review_db, src.learning_db, src.lineage_path)

    def test_snapshot_matches_direct_grant(self):
        with tempfile.TemporaryDirectory() as folder:
            src = _TempSources(Path(folder))
            src.add_grant("虚构学生甲", "虚构学校A", _epoch(4), _epoch(6))
            snap = self._build(src)
            direct = approved_grant(src.review_db, student_name="虚构学生甲", submitted_at=_iso(5))
            cached = approved_grant(src.review_db, student_name="虚构学生甲",
                                    submitted_at=_iso(5), snapshot=snap)
            self.assertEqual(cached, direct)
            self.assertIsNotNone(cached["grant"])

    def test_snapshot_matches_direct_watch(self):
        with tempfile.TemporaryDirectory() as folder:
            src = _TempSources(Path(folder))
            src.set_lineage([{"key": "BVSNAP:P1", "duration_seconds": 100.0}])
            src.add_session("snap1", "虚构学生甲", effective=90.0, required=0)
            src.add_heartbeat("snap1", "BVSNAP:P1", 92.0, accepted=1)
            snap = self._build(src)
            direct = watch_summary(learning_db=src.learning_db, lineage=load_lineage(src.lineage_path),
                                   student_name="虚构学生甲", assignment_title="虚构作业一")
            cached = watch_summary(learning_db=src.learning_db, lineage=load_lineage(src.lineage_path),
                                   student_name="虚构学生甲", assignment_title="虚构作业一",
                                   snapshot=snap)
            self.assertEqual(cached, direct)
            self.assertAlmostEqual(cached["max_position_ratio"], 0.92)

    def test_snapshot_matches_direct_submission(self):
        with tempfile.TemporaryDirectory() as folder:
            src = _TempSources(Path(folder))
            src.add_submission("虚构学生甲", "虚构学校A", "虚构作业一", _iso(5))
            snap = self._build(src)
            direct = submission_by_name_title(src.review_db, student_name="虚构学生甲",
                                              assignment_title="虚构作业一")
            cached = submission_by_name_title(src.review_db, student_name="虚构学生甲",
                                              assignment_title="虚构作业一", snapshot=snap)
            self.assertEqual(cached, direct)

    def test_snapshot_flags_name_collision(self):
        with tempfile.TemporaryDirectory() as folder:
            src = _TempSources(Path(folder))
            src.add_grant("虚构同名", "虚构学校A", _epoch(4), _epoch(6), request_id="r1")
            src.add_grant("虚构同名", "虚构学校B", _epoch(4), _epoch(6), request_id="r2")
            snap = self._build(src)
            cached = approved_grant(src.review_db, student_name="虚构同名",
                                    submitted_at=_iso(5), snapshot=snap)
            self.assertTrue(cached["needs_manual_match"])
            self.assertIsNone(cached["grant"])

    def test_snapshot_never_modifies_sources(self):
        with tempfile.TemporaryDirectory() as folder:
            src = _TempSources(Path(folder))
            src.add_grant("虚构学生甲", "虚构学校A", _epoch(4), _epoch(6))
            src.set_lineage([{"key": "BVSNAP:P2", "duration_seconds": 60}])
            src.add_session("snap2", "虚构学生甲", effective=60.0)
            src.add_submission("虚构学生甲", "虚构学校A", "虚构作业一", _iso(5))
            before = (src.digest(src.review_db), src.digest(src.learning_db),
                      src.digest(src.lineage_path))
            self._build(src)  # 构造即读完全部数据源
            after = (src.digest(src.review_db), src.digest(src.learning_db),
                     src.digest(src.lineage_path))
            self.assertEqual(before, after)
