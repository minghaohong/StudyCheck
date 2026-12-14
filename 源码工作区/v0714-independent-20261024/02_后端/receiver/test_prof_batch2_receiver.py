# -*- coding: utf-8 -*-
"""prof-batch2 接收端新测试（第 1、2、4 项 + 附 A、附 B）。

只依赖标准库 unittest + 临时库，不碰生产、不联网。
跑法（在 02_后端/receiver 目录下）：
    python -m unittest test_prof_batch2_receiver -v

fixture 口径（计划 §2）：
- 黄品溢 12-06 真实心跳形态：同一 video_key、位置恒定 1263.304807、
  playing=1、间隔 5 秒、连续 8.5 小时；
- 合成 15 小时单日 → 计 12 小时整（43200 秒）；
- 贡磊 day01：runtime_error 载荷 → score NULL、待复核；
  陈文轩式真实内容 0 分 → 仍记 0 分。
"""

from __future__ import annotations

import ast
import contextlib
import gc
import hashlib
import json
import re
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

_HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(_HERE))

import timer_store as ts  # noqa: E402
import receiver_server_current as rsc  # noqa: E402

try:
    import receiver_server as rsl  # noqa: E402
except Exception:  # pragma: no cover -  live 模块缺 Django 时跳过镜像断言
    rsl = None


def _hb(t, *, pos, student="造数据甲", session="sess-1", vkey="v1",
        supervision_mode="", seek=False, seq=None):
    row = {
        "timestamp": t,
        "foreground": True,
        "playing": True,
        "interaction_ok": True,
        "speed": 1.0,
        "video_key": vkey,
        "segment_id": "s1",
        "watch_id": "0",
        "student_id": student,
        "session_id": session,
        "heartbeat_seq": seq if seq is not None else int(t),
        "position_seconds": pos,
    }
    if supervision_mode:
        row["supervision_mode"] = supervision_mode
    if seek:
        row["seek"] = True
    return row


def _payload(*, upload_id, student_id="stu-1", student_name="造数据甲",
             school="示例学校", assignment="视觉学习第一期", day="day01",
             score=90, status="passed", summary="自查通过",
             issues=None, extra=None, checked_at="2026-12-06 18:00:00"):
    result = {
        "student_id": student_id,
        "student_name": student_name,
        "score": score,
        "max_score": 100,
        "status": status,
        "summary": summary,
        "issues": issues or [],
        "extra": extra or {},
    }
    if extra is not None:
        result["extra"] = extra
    return {
        "upload_id": upload_id,
        "source": "test",
        "schema_version": "1.0",
        "batch": {
            "batch_id": "batch-001",
            "assignment_name": assignment,
            "assignment_id": assignment,
            "checked_at": checked_at,
            "school_name": school,
            "learning_day_key": day,
        },
        "results": [result],
    }


def _row(db_path, sql, params=()):
    # closing：with sqlite3.connect 只提交不关闭，须显式 close，
    # 否则连接对象成环、Windows 上删临时目录时仍占着 review_results.db。
    with closing(sqlite3.connect(db_path)) as conn:
        conn.row_factory = sqlite3.Row
        row = conn.execute(sql, params).fetchone()
    return dict(row) if row is not None else None


@contextlib.contextmanager
def _tempdir():
    """TemporaryDirectory + 收尾先 gc.collect() 再删目录。

    产品函数（ts.* / rsc.*）内部的 with-sqlite 连接只提交不关闭、对象
    成环后只靠循环 GC 才释放句柄；测试本身关不掉它们，须在删目录前
    强制收一轮 GC，否则 Windows 上 WinError 32（Linux 上删已打开的
    文件不报错，所以只在 MING 上现形）。
    """
    tmp = tempfile.TemporaryDirectory()
    try:
        yield tmp.name
    finally:
        gc.collect()
        tmp.cleanup()


class FreezeAndCapTests(unittest.TestCase):
    """第 2 项：evaluate_effective_seconds 的位置冻结 + 单日上限。"""

    def test_huang_pinyi_frozen_position_counts_nothing_after_window(self):
        # 黄品溢 12-06 形态：位置 1263.304807 连续 8.5 小时不动，playing 全程 1。
        rows = [
            _hb(t, pos=1263.304807, student="黄品溢", session="sess-huang",
                vkey="57ff6b74ee", seq=i)
            for i, t in enumerate(range(0, 8 * 3600 + 1800 + 1, 5))
        ]
        result = ts.evaluate_effective_seconds(rows, params=ts.DEFAULT_DECISION_PARAMS)
        # 冻结窗口 120 秒内最多计 120 秒，其余 8.5 小时全 0（远小于原口径 30600 秒）。
        self.assertLessEqual(result.effective_seconds, 130.0)
        self.assertTrue(any("position_frozen" in r for s in result.segments for r in s.reasons))
        frozen = [s for s in result.segments if "position_frozen" in s.reasons]
        self.assertGreater(len(frozen), 1000)

    def test_fifteen_hour_day_counts_twelve_hours(self):
        rows = [_hb(t, pos=float(t), seq=i) for i, t in enumerate(range(0, 15 * 3600 + 1, 5))]
        result = ts.evaluate_effective_seconds(rows, params=ts.DEFAULT_DECISION_PARAMS)
        self.assertEqual(result.effective_seconds, 43200.0)
        self.assertTrue(any("daily_cap" in r for s in result.segments for r in s.reasons))

    def test_seek_resets_freeze_window(self):
        rows = [_hb(t, pos=100.0, seq=i) for i, t in enumerate(range(0, 205, 5))]
        rows.append(_hb(205, pos=900.0, seek=True, seq=1000))
        rows += [_hb(t, pos=float(t), seq=2000 + i) for i, t in enumerate(range(210, 310, 5))]
        result = ts.evaluate_effective_seconds(rows, params=ts.DEFAULT_DECISION_PARAMS)
        # 冻结前 120 秒 + seek 后推进段（seek 当段不计，其后 95 秒计入）。
        self.assertGreaterEqual(result.effective_seconds, 120.0)
        self.assertLessEqual(result.effective_seconds, 230.0)
        tail = [s for s in result.segments if s.start_ts >= 210]
        self.assertTrue(any(s.counted for s in tail))

    def test_low_supervision_skips_freeze_but_not_daily_cap(self):
        rows = [
            _hb(t, pos=0.0, student="造数据乙", session="sess-low",
                supervision_mode="official_page_low", seq=i)
            for i, t in enumerate(range(0, 8 * 3600 + 1800 + 1, 5))
        ]
        result = ts.evaluate_effective_seconds(rows, params=ts.DEFAULT_DECISION_PARAMS)
        # 低监管：位置恒 0 也不判冻结，8.5 小时照计（< 12 小时上限）。
        self.assertEqual(result.effective_seconds, 30600.0)
        self.assertFalse(any("position_frozen" in r for s in result.segments for r in s.reasons))
        rows15 = [
            _hb(t, pos=0.0, student="造数据乙", session="sess-low",
                supervision_mode="official_page_low", seq=i)
            for i, t in enumerate(range(0, 15 * 3600 + 1, 5))
        ]
        result15 = ts.evaluate_effective_seconds(rows15, params=ts.DEFAULT_DECISION_PARAMS)
        self.assertEqual(result15.effective_seconds, 43200.0)

    def test_decision_params_expose_new_fields_and_config_roundtrip(self):
        self.assertEqual(ts.DEFAULT_DECISION_PARAMS.daily_cap_seconds, 43200.0)
        self.assertEqual(ts.DEFAULT_DECISION_PARAMS.position_freeze_window_seconds, 120.0)
        with _tempdir() as d:
            cfg = Path(d) / "timer_decision_config.json"
            updated = ts.update_decision_params(cfg, {"daily_cap_seconds": 3600.0}, actor="测试", reason="收紧")
            self.assertEqual(updated.daily_cap_seconds, 3600.0)
            self.assertEqual(ts.load_decision_params(cfg).daily_cap_seconds, 3600.0)
            with self.assertRaises(ValueError):
                ts.update_decision_params(cfg, {"daily_cap_seconds": -1}, actor="测试")


class ApplyHeartbeatFreezeTests(unittest.TestCase):
    """第 2 项：apply_heartbeat 落库链路与心跳表一致（冻结段 accepted=0）。"""

    def test_frozen_heartbeats_recorded_rejected(self):
        with _tempdir() as d:
            db = Path(d) / "learning_sessions.db"
            session = ts.create_session(db, student_id="黄品溢", required_seconds=1505,
                                        assignment_key="视觉学习第一期")
            base = 1700000000
            for i in range(40):
                ts.apply_heartbeat(
                    db, session["session_id"], student_id="黄品溢",
                    video_key="57ff6b74ee", position_seconds=1263.304807,
                    foreground=True, playing=True, client_timestamp=float(base + i * 5),
                    heartbeat_seq=i + 1, interaction_ok=True, speed=1.0, now=float(base + i * 5),
                )
            view = ts.get_session(db, session["session_id"], student_id="黄品溢")
            self.assertLessEqual(view["effective_seconds"], 130.0)
            with closing(sqlite3.connect(db)) as conn:
                rows = conn.execute(
                    "SELECT accepted, reason FROM learning_heartbeats ORDER BY heartbeat_seq"
                ).fetchall()
            frozen = [r for r in rows if r[1] == "position_frozen"]
            self.assertGreater(len(frozen), 5)
            self.assertTrue(all(r[0] == 0 for r in frozen))


class WatchGateTests(unittest.TestCase):
    """第 1 项：提交时长门禁。"""

    def _learning_db_with_watch(self, tmp, *, seconds, student="stu-1"):
        db = Path(tmp) / "learning_sessions.db"
        session = ts.create_session(db, student_id=student, required_seconds=1505,
                                    assignment_key="视觉学习第一期")
        base = 1700000000
        count = int(seconds // 5) + 1
        for i in range(count):
            ts.apply_heartbeat(
                db, session["session_id"], student_id=student,
                video_key="v1", position_seconds=float(i * 5),
                foreground=True, playing=True, client_timestamp=float(base + i * 5),
                heartbeat_seq=i + 1, interaction_ok=True, speed=1.0, now=float(base + i * 5),
            )
        return db

    def test_gate_blocks_and_passes(self):
        with _tempdir() as d:
            db = self._learning_db_with_watch(d, seconds=100)
            gate = rsc.check_watch_time_gate(
                db, student_id="stu-1", student_name="造数据甲", school_name="示例学校",
                assignment_key="视觉学习第一期", learning_day_key="day01",
                required_seconds=1505,
            )
            self.assertFalse(gate["met"])
            self.assertEqual(gate["reason"], "watch_time_insufficient")
            self.assertGreater(gate["shortfall_seconds"], 1300)
            blocker = rsc.watch_time_blocker(gate)
            self.assertEqual(blocker["code"], "watch_time_insufficient")
            self.assertEqual(blocker["level"], "block")
            gate2 = rsc.check_watch_time_gate(
                db, student_id="stu-1", assignment_key="视觉学习第一期",
                required_seconds=100,
            )
            self.assertTrue(gate2["met"])

    def test_text_task_with_zero_required_is_not_blocked(self):
        with _tempdir() as d:
            gate = rsc.check_watch_time_gate(
                Path(d) / "missing.db", student_id="stu-1",
                assignment_key="文字任务", required_seconds=0,
            )
            self.assertTrue(gate["met"])
            self.assertEqual(gate["reason"], "no_watch_requirement")

    def test_resubmit_after_scored_passes_gate(self):
        with _tempdir() as d:
            review_db = Path(d) / "review_results.db"
            rsc.init_db(review_db)
            rsc.save_payload(review_db, _payload(upload_id="up-scored", score=90))
            db = self._learning_db_with_watch(d, seconds=0)
            gate = rsc.check_watch_time_gate(
                db, student_id="stu-1", student_name="造数据甲", school_name="示例学校",
                assignment_key="视觉学习第一期", learning_day_key="day01",
                required_seconds=99999, review_db_path=review_db,
            )
            self.assertTrue(gate["met"])
            self.assertEqual(gate["reason"], "already_scored")

    def test_save_payload_enforces_gate(self):
        with _tempdir() as d:
            review_db = Path(d) / "review_results.db"
            rsc.init_db(review_db)
            db = self._learning_db_with_watch(d, seconds=100)
            with self.assertRaises(rsc.WatchTimeInsufficientError) as ctx:
                rsc.save_payload(
                    review_db, _payload(upload_id="up-blocked", score=90),
                    learning_db_path=db, watch_required_seconds=1505,
                )
            self.assertEqual(ctx.exception.blocker["code"], "watch_time_insufficient")
            self.assertIsNone(_row(review_db, "SELECT id FROM review_results"))
            # 门槛满足后同一载荷可交。
            rsc.save_payload(
                review_db, _payload(upload_id="up-ok", score=90),
                learning_db_path=db, watch_required_seconds=100,
            )
            self.assertIsNotNone(_row(review_db, "SELECT id FROM review_results"))


class GraderFaultTests(unittest.TestCase):
    """第 4 项：批改器故障 0 分改待复核（score NULL）。"""

    def test_runtime_error_becomes_null_pending_review(self):
        with _tempdir() as d:
            review_db = Path(d) / "review_results.db"
            rsc.init_db(review_db)
            payload = _payload(
                upload_id="up-gonglei", student_name="贡磊", score=0, status="error",
                summary="本机 Codex 不可用，已跳过 AI 自查提交，等待老师人工复核。",
                issues=[{"type": "runtime_error", "level": "error",
                         "message": "Codex CLI 返回异常。", "location": "self_check"}],
                extra={"self_check": {"passed": False, "duration_seconds": 0.0}},
            )
            rsc.save_payload(review_db, payload)
            row = _row(review_db, "SELECT score, status, grade_pending_reason FROM review_results")
            self.assertIsNone(row["score"])
            self.assertEqual(row["status"], "needs_manual_review")
            self.assertEqual(row["grade_pending_reason"], "grader_fault")

    def test_frontend_null_score_is_accepted(self):
        with _tempdir() as d:
            review_db = Path(d) / "review_results.db"
            rsc.init_db(review_db)
            payload = _payload(upload_id="up-null", student_name="贡磊", score=None,
                               status="needs_manual_review",
                               summary="本机 Codex 不可用，已跳过 AI 自查提交，等待老师人工复核。")
            rsc.save_payload(review_db, payload)
            row = _row(review_db, "SELECT score FROM review_results")
            self.assertIsNone(row["score"])

    def test_real_zero_score_is_untouched(self):
        # 陈文轩式真实内容原因 0 分：无 runtime_error、无 Codex 信号。
        with _tempdir() as d:
            review_db = Path(d) / "review_results.db"
            rsc.init_db(review_db)
            payload = _payload(
                upload_id="up-real0", student_name="陈文轩", score=0, status="failed",
                summary="答案与题目要求不符。",
                issues=[{"type": "content", "level": "error", "message": "答非所问。"}],
            )
            rsc.save_payload(review_db, payload)
            row = _row(review_db, "SELECT score, status, grade_pending_reason FROM review_results")
            self.assertEqual(row["score"], 0)
            self.assertEqual(row["grade_pending_reason"], "")

    def test_old_db_with_notnull_score_is_migrated(self):
        # 老库 score NOT NULL：init_db 重建为可空，旧数据原样保留。
        with _tempdir() as d:
            review_db = Path(d) / "review_results.db"
            with closing(sqlite3.connect(review_db)) as conn:
                conn.execute(
                    "CREATE TABLE review_results (id INTEGER PRIMARY KEY AUTOINCREMENT,"
                    " upload_id TEXT, source TEXT, schema_version TEXT, batch_id TEXT,"
                    " class_name TEXT, school_name TEXT, assignment_name TEXT, assignment_id TEXT,"
                    " assignment_key TEXT, learning_day_key TEXT, learning_day_label TEXT,"
                    " learning_day_index INTEGER, learning_total_days INTEGER,"
                    " is_final_learning_day INTEGER, checked_at TEXT, task_start_date TEXT,"
                    " task_end_date TEXT, source_ip TEXT, student_id TEXT, student_name TEXT,"
                    " score REAL NOT NULL, max_score REAL, status TEXT, summary TEXT,"
                    " issues_json TEXT, extra_json TEXT, raw_result_json TEXT,"
                    " created_at TEXT, updated_at TEXT, reminded_at TEXT,"
                    " reminder_batch_id TEXT, reported_at TEXT, report_batch_id TEXT)"
                )
                conn.execute(
                    "INSERT INTO review_results (upload_id, source, schema_version, batch_id,"
                    " class_name, school_name, assignment_name, assignment_key, learning_day_key,"
                    " checked_at, student_id, student_name,"
                    " score, max_score, status, issues_json, extra_json, raw_result_json,"
                    " created_at, updated_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    ("up-old", "test", "1.0", "b1", "", "示例学校", "视觉学习第一期",
                     "视觉学习第一期", "day01",
                     "2026-12-06 18:00:00", "stu-1", "造数据甲", 88, 100, "passed",
                     "[]", "{}", "{}", "2026-12-06 18:00:00", "2026-12-06 18:00:00"),
                )
                # closing 只调 close、不提交；原 with 的隐式提交须显式补上，
                # 否则 INSERT 随 close 回滚、init_db 后读不到旧行。
                conn.commit()
            rsc.init_db(review_db)
            row = _row(review_db, "SELECT score FROM review_results")
            self.assertEqual(row["score"], 88)
            with closing(sqlite3.connect(review_db)) as conn:
                info = {r[1]: r for r in conn.execute("PRAGMA table_info(review_results)").fetchall()}
            self.assertEqual(info["score"][3], 0)  # notnull=0，可空
            self.assertIn("grade_pending_reason", info)


class ReviewHistoryTests(unittest.TestCase):
    """附 A：重提交不再丢旧分（评审历史表）。"""

    def _submit(self, review_db, upload_id, score, checked_at, sub_id, content_hash):
        payload = _payload(upload_id=upload_id, score=score)
        payload["batch"]["checked_at"] = checked_at
        payload["results"][0]["extra"] = {
            "submission_id": sub_id, "content_sha256": content_hash,
        }
        return rsc.save_payload(review_db, payload)

    def test_resubmit_archives_old_version(self):
        with _tempdir() as d:
            review_db = Path(d) / "review_results.db"
            rsc.init_db(review_db)
            # 冯雅诗式：同一（作业、天）先 94 分、再 90 分。
            self._submit(review_db, "up-v1", 94, "2026-12-06 17:12:06", "sub-1", "a" * 64)
            self._submit(review_db, "up-v2", 90, "2026-12-06 17:30:00", "sub-2", "b" * 64)
            current = _row(review_db, "SELECT score, checked_at FROM review_results")
            self.assertEqual(current["score"], 90)
            history = rsc.list_review_history(
                review_db, school_name="示例学校", assignment_key="视觉学习第一期",
                learning_day_key="day01", student_name="造数据甲",
            )
            self.assertEqual(len(history), 1)
            self.assertEqual(history[0]["score"], 94)
            self.assertEqual(history[0]["checked_at"], "2026-12-06 17:12:06")
            self.assertEqual(history[0]["content_sha256"], "a" * 64)
            self.assertEqual(history[0]["version"], 1)

    @unittest.skipUnless(rsl is not None, "live receiver_server 模块不可导入")
    def test_live_receiver_mirrors_current(self):
        # 线上入口 receiver_server.py 与 _current 同步：门禁 + 故障 + 历史三处同行为。
        with _tempdir() as d:
            review_db = Path(d) / "review_results.db"
            rsl.init_db(review_db)
            payload = _payload(
                upload_id="up-live-fault", student_name="贡磊", score=0, status="error",
                summary="本机 Codex 不可用，已跳过 AI 自查提交，等待老师人工复核。",
                issues=[{"type": "runtime_error", "level": "error",
                         "message": "Codex CLI 返回异常。"}],
            )
            rsl.save_payload(review_db, payload)
            row = _row(review_db, "SELECT score, status, grade_pending_reason FROM review_results")
            self.assertIsNone(row["score"])
            self.assertEqual(row["grade_pending_reason"], "grader_fault")
            gate = rsl.check_watch_time_gate(
                Path(d) / "missing.db", student_id="stu-1",
                assignment_key="视觉学习第一期", required_seconds=1505,
            )
            self.assertFalse(gate["met"])


class VideoKeyMapTests(unittest.TestCase):
    """附 B：video_key 注册表（sha1(url)[:10] 与前端同口径）。"""

    def test_register_lookup_and_url_fallback(self):
        with _tempdir() as d:
            db = Path(d) / "learning_sessions.db"
            url = "https://www.bilibili.com/video/BV1UTNP62EU1?p=3"
            expected_key = hashlib.sha1(url.encode("utf-8")).hexdigest()[:10]
            self.assertEqual(ts.video_key_for_url(url), expected_key)
            self.assertIsNone(ts.lookup_video_key(db, expected_key))
            ts.register_video_key(
                db, expected_key, title="铁头山羊 P3", url=url,
                required_seconds=1505, assignment_key="26级电子方向逐视频作业",
                learning_day_key="day03",
            )
            found = ts.lookup_video_key(db, expected_key)
            self.assertEqual(found["title"], "铁头山羊 P3")
            self.assertEqual(found["url"], url)
            self.assertEqual(found["required_seconds"], 1505.0)
            # 老客户端反推：只给 task_config 分集 URL 也能建映射。
            resolved = ts.resolve_video_key_by_url(
                db, [{"url": "https://example.com/v2.mp4", "title": "第二集",
                      "video_duration_seconds": 209}],
                assignment_key="视觉学习第一期",
            )
            key2 = hashlib.sha1("https://example.com/v2.mp4".encode("utf-8")).hexdigest()[:10]
            self.assertEqual(resolved[key2], "https://example.com/v2.mp4")
            self.assertEqual(ts.lookup_video_key(db, key2)["title"], "第二集")

    def test_unmapped_keys_list(self):
        with _tempdir() as d:
            db = Path(d) / "learning_sessions.db"
            ts.record_unmapped_key(db, "deadbeef01")
            ts.record_unmapped_key(db, "deadbeef01")
            listed = ts.list_unmapped_keys(db)
            self.assertEqual(len(listed), 1)
            self.assertEqual(listed[0]["video_key"], "deadbeef01")
            self.assertEqual(listed[0]["heartbeat_count"], 2)


class BurstTests(unittest.TestCase):
    """prof-20261208 I04:10 分钟内满分超过 4 个转人工(第 5 个起 hold)。"""

    def _seed_full_marks(self, review_db, times):
        # 评审行按(作业,天,学生)唯一:每天一集,对应真实形态(day01-day07 各 1 集)。
        for i, t in enumerate(times):
            rsc.save_payload(review_db, _payload(
                upload_id=f"up-burst-{i}", score=100, status="passed",
                day=f"day0{i + 1}", checked_at=t, summary="自查通过。"))

    def _all_rows(self, review_db):
        with closing(sqlite3.connect(review_db)) as conn:
            return conn.execute(
                "SELECT score, status, grade_pending_reason FROM review_results "
                "ORDER BY id").fetchall()

    def test_fifth_full_mark_in_10min_held(self):
        # 12-07 实测形态:陈跃欣 7 个/95 秒、谢文海 7 个/5 分 34 秒。
        with _tempdir() as d:
            review_db = Path(d) / "review_results.db"
            rsc.init_db(review_db)
            self._seed_full_marks(review_db, [
                "2026-12-06 18:00:00", "2026-12-06 18:02:00",
                "2026-12-06 18:04:00", "2026-12-06 18:06:00",
            ])
            rsc.save_payload(review_db, _payload(
                upload_id="up-burst-5", score=100, status="passed",
                day="day05", checked_at="2026-12-06 18:08:00", summary="自查通过。"))
            rows = self._all_rows(review_db)
            self.assertEqual(len(rows), 5)
            for score, status, reason in rows[:4]:
                self.assertEqual(score, 100)
                self.assertEqual(status, "passed")
                self.assertEqual(reason, "")
            self.assertIsNone(rows[4][0])
            self.assertEqual(rows[4][1], "needs_manual_review")
            self.assertEqual(rows[4][2], "burst_full_marks")

    def test_fourth_full_mark_passes_and_window_expires(self):
        with _tempdir() as d:
            review_db = Path(d) / "review_results.db"
            rsc.init_db(review_db)
            self._seed_full_marks(review_db, [
                "2026-12-06 18:00:00", "2026-12-06 18:02:00",
                "2026-12-06 18:04:00",
            ])
            rsc.save_payload(review_db, _payload(
                upload_id="up-burst-4", score=100, status="passed",
                day="day04", checked_at="2026-12-06 18:06:00", summary="自查通过。"))
            rows = self._all_rows(review_db)
            self.assertEqual(len(rows), 4)
            self.assertEqual(rows[3][0], 100)
            self.assertEqual(rows[3][2], "")
            # 11 分钟前的满分已出窗口:再来 1 个也不触发。
            rsc.save_payload(review_db, _payload(
                upload_id="up-burst-late", score=100, status="passed",
                day="day05", checked_at="2026-12-06 18:20:00", summary="自查通过。"))
            rows = self._all_rows(review_db)
            self.assertEqual(rows[4][0], 100)
            self.assertEqual(rows[4][2], "")

    def test_non_full_marks_do_not_count(self):
        # 曾岳阳形态:3 满分 + 1 个 88.33,不触发。
        with _tempdir() as d:
            review_db = Path(d) / "review_results.db"
            rsc.init_db(review_db)
            for i, (t, s) in enumerate([
                    ("2026-12-06 18:00:00", 100), ("2026-12-06 18:02:00", 100),
                    ("2026-12-06 18:04:00", 100), ("2026-12-06 18:06:00", 88.33)]):
                rsc.save_payload(review_db, _payload(
                    upload_id=f"up-mix-{i}", score=s, status="passed",
                    day=f"day0{i + 1}", checked_at=t, summary="自查通过。"))
            rsc.save_payload(review_db, _payload(
                upload_id="up-mix-5", score=100, status="passed",
                day="day05", checked_at="2026-12-06 18:08:00", summary="自查通过。"))
            rows = self._all_rows(review_db)
            self.assertEqual(rows[4][0], 100)
            self.assertEqual(rows[4][2], "")


class ZeroWatchTests(unittest.TestCase):
    """prof-20261208 I04:当天 0 观看出分转人工。"""

    def test_no_heartbeat_that_day_held(self):
        with _tempdir() as d:
            review_db = Path(d) / "review_results.db"
            rsc.init_db(review_db)
            db = Path(d) / "learning_sessions.db"
            ts.create_session(db, student_id="stu-1", required_seconds=1505,
                              assignment_key="视觉学习第一期")
            rsc.save_payload(
                review_db, _payload(upload_id="up-zw", score=90),
                learning_db_path=db,
            )
            row = _row(review_db, "SELECT score, status, grade_pending_reason FROM review_results")
            self.assertIsNone(row["score"])
            self.assertEqual(row["status"], "needs_manual_review")
            self.assertEqual(row["grade_pending_reason"], "zero_watch_scored")

    def test_with_watch_passes_and_no_learning_db_skips(self):
        with _tempdir() as d:
            review_db = Path(d) / "review_results.db"
            rsc.init_db(review_db)
            db = Path(d) / "learning_sessions.db"
            session = ts.create_session(db, student_id="stu-1", required_seconds=1505,
                                        assignment_key="视觉学习第一期")
            from datetime import datetime as _dt, timezone as _tz
            base = _dt(2026, 12, 6, 10, 0, tzinfo=_tz.utc).timestamp()
            for i in range(21):
                ts.apply_heartbeat(
                    db, session["session_id"], student_id="stu-1",
                    video_key="v1", position_seconds=float(i * 5),
                    foreground=True, playing=True, client_timestamp=float(base + i * 5),
                    heartbeat_seq=i + 1, interaction_ok=True, speed=1.0,
                    now=float(base + i * 5),
                )
            rsc.save_payload(
                review_db, _payload(upload_id="up-zw-ok", score=90),
                learning_db_path=db,
            )
            row = _row(review_db, "SELECT score, grade_pending_reason FROM review_results")
            self.assertEqual(row["score"], 90)
            self.assertEqual(row["grade_pending_reason"], "")
            # 不传 learning_db_path:不判,直接过(换天,避免同一评审行 upsert)。
            rsc.save_payload(review_db, _payload(upload_id="up-zw-skip", score=90, day="day02"))
            rows = _row(review_db, "SELECT COUNT(*) c FROM review_results")
            self.assertEqual(rows["c"], 2)


class ShortAnswerTests(unittest.TestCase):
    """prof-20261208 I04:单集作答 < 60 秒出满分转人工(字段缺失不判)。"""

    def test_short_answer_full_mark_held(self):
        with _tempdir() as d:
            review_db = Path(d) / "review_results.db"
            rsc.init_db(review_db)
            rsc.save_payload(review_db, _payload(
                upload_id="up-sa", score=100, status="passed",
                extra={"answer_seconds": 30}))
            row = _row(review_db, "SELECT score, status, grade_pending_reason FROM review_results")
            self.assertIsNone(row["score"])
            self.assertEqual(row["status"], "needs_manual_review")
            self.assertEqual(row["grade_pending_reason"], "short_answer_full_mark")

    def test_long_answer_and_missing_field_pass(self):
        with _tempdir() as d:
            review_db = Path(d) / "review_results.db"
            rsc.init_db(review_db)
            rsc.save_payload(review_db, _payload(
                upload_id="up-sa-ok", score=100, status="passed", day="day01",
                extra={"answer_seconds": 300}))
            rsc.save_payload(review_db, _payload(
                upload_id="up-sa-missing", score=100, status="passed", day="day02"))
            rsc.save_payload(review_db, _payload(
                upload_id="up-sa-nonfull", score=90, status="passed", day="day03",
                extra={"answer_seconds": 30}))
            with closing(sqlite3.connect(review_db)) as conn:
                rows = conn.execute(
                    "SELECT score, grade_pending_reason FROM review_results "
                    "ORDER BY id").fetchall()
            self.assertEqual([r[0] for r in rows], [100, 100, 90])
            self.assertTrue(all(r[1] == "" for r in rows))




# ---------------------------------------------------------------------------
# prof-20261208 I05：close_idle_sessions 测试（接在 __main__ 块之后，
# 与 P-I04 的测试互不重叠，两个补丁可独立 apply）。
# ---------------------------------------------------------------------------

class IdleCloseTests(unittest.TestCase):
    """空闲超 30 分钟无心跳的 active 会话自动 finished。"""

    def test_idle_session_finished_and_fresh_kept(self):
        with _tempdir() as d:
            db = Path(d) / "learning_sessions.db"
            base = 1796500000.0
            old = ts.create_session(db, student_id="stu-1", required_seconds=1505,
                                    assignment_key="视觉学习第一期", now=base)
            fresh = ts.create_session(db, student_id="stu-1", required_seconds=1505,
                                      assignment_key="视觉学习第一期", now=base + 3600)
            # old 会话最后心跳 31 分钟前，fresh 会话 29 分钟前。
            for session, t in ((old, base + 3600 - 31 * 60),
                               (fresh, base + 3600 - 29 * 60)):
                ts.apply_heartbeat(
                    db, session["session_id"], student_id="stu-1",
                    video_key="v1", position_seconds=10.0,
                    foreground=True, playing=True, client_timestamp=t,
                    heartbeat_seq=1, interaction_ok=True, speed=1.0, now=t)
            done = ts.close_idle_sessions(db, idle_minutes=30, now=base + 3600)
            self.assertEqual(done, [old["session_id"]])
            self.assertEqual(ts.get_session(db, old["session_id"], admin=True)["status"], "finished")
            self.assertEqual(ts.get_session(db, fresh["session_id"], admin=True)["status"], "active")

    def test_never_heartbeated_uses_started_at(self):
        with _tempdir() as d:
            db = Path(d) / "learning_sessions.db"
            base = 1796500000.0
            session = ts.create_session(db, student_id="stu-1", required_seconds=1505,
                                        assignment_key="视觉学习第一期", now=base)
            done = ts.close_idle_sessions(db, idle_minutes=30, now=base + 31 * 60)
            self.assertEqual(done, [session["session_id"]])

    def test_unparseable_timestamp_skipped_not_killed(self):
        with _tempdir() as d:
            db = Path(d) / "learning_sessions.db"
            session = ts.create_session(db, student_id="stu-1", required_seconds=1505,
                                        assignment_key="视觉学习第一期", now=1796500000.0)
            with closing(sqlite3.connect(db)) as conn:
                conn.execute("UPDATE learning_sessions SET server_started_at = 'bad-ts'"
                             " WHERE session_id = ?", (session["session_id"],))
                conn.commit()
            done = ts.close_idle_sessions(db, idle_minutes=30, now=1796500000.0 + 3600)
            self.assertEqual(done, [])

class FixGongleiHistorySchemaTests(unittest.TestCase):
    """A17 补丁：fix_gonglei_day01_staging.py 的 INSERT 列须与已部署的
    review_history 表一致。2026-12-10 生产执行曾因脚本写 assignment_name
    （该表没有此列，只有 assignment_key）而失败、生产零改动；修正为
    assignment_key 后先在备份库验过、再在生产跑通（id 7398 已归档）。
    表结构口径一律从同目录 receiver_server.py 的 CREATE TABLE 现读，不假设。"""

    @staticmethod
    def _deployed_create(table):
        src = (_HERE / "receiver_server.py").read_text(encoding="utf-8")
        m = re.search(
            r"CREATE TABLE IF NOT EXISTS " + re.escape(table) + r" \((.*?)\)",
            src, re.S)
        assert m, f"receiver_server.py 里找不到 {table} 建表"
        return "CREATE TABLE IF NOT EXISTS " + table + " (" + m.group(1) + ")"

    @staticmethod
    def _deployed_columns(table):
        ddl = FixGongleiHistorySchemaTests._deployed_create(table)
        inner = ddl[ddl.index("(") + 1:ddl.rindex(")")]
        return [line.strip().split()[0] for line in inner.splitlines()
                if line.strip()]

    def test_insert_columns_match_deployed_history_schema(self):
        deployed = self._deployed_columns("review_history")
        self.assertIn("assignment_key", deployed)
        self.assertNotIn("assignment_name", deployed)
        # INSERT 是多行相邻字面量拼接，须先经 ast 合并再取列名，
        # 直接对源码正则会把引号/换行也切进列名。
        tree = ast.parse((_HERE / "fix_gonglei_day01_staging.py").read_text(encoding="utf-8"))
        insert_sql = next(
            node.value for node in ast.walk(tree)
            if isinstance(node, ast.Constant) and isinstance(node.value, str)
            and "INSERT INTO review_history" in node.value)
        m = re.search(r"INSERT INTO review_history \((.*?)\)", insert_sql, re.S)
        assert m, "脚本里找不到 INSERT INTO review_history"
        for col in [c.strip() for c in m.group(1).split(",") if c.strip()]:
            self.assertIn(col, deployed, f"脚本 INSERT 列 {col} 不在已部署 review_history 表里")

    def test_confirm_archives_with_assignment_key(self):
        # 端到端：按已部署口径建 review_history + submissions 表，
        # 放一行贡磊 day01 故障 0 分，跑脚本 --confirm。
        with _tempdir() as d:
            db = Path(d) / "review_results.db"
            with closing(sqlite3.connect(db)) as conn:
                conn.execute(self._deployed_create("review_history"))
                conn.execute(self._deployed_create("submissions"))
                conn.execute(
                    "CREATE TABLE review_results (id INTEGER PRIMARY KEY AUTOINCREMENT,"
                    " school_name TEXT NOT NULL, student_name TEXT NOT NULL,"
                    " assignment_name TEXT NOT NULL, assignment_key TEXT NOT NULL,"
                    " learning_day_key TEXT NOT NULL, learning_day_label TEXT NOT NULL,"
                    " checked_at TEXT NOT NULL, score REAL, max_score REAL NOT NULL,"
                    " status TEXT NOT NULL, summary TEXT, issues_json TEXT NOT NULL,"
                    " student_id TEXT NOT NULL DEFAULT '', upload_id TEXT NOT NULL DEFAULT '',"
                    " grade_pending_reason TEXT NOT NULL DEFAULT '', updated_at TEXT NOT NULL)")
                conn.execute(
                    "INSERT INTO review_results (school_name, student_name, assignment_name,"
                    " assignment_key, learning_day_key, learning_day_label, checked_at, score,"
                    " max_score, status, summary, issues_json, student_id, upload_id, updated_at)"
                    " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    ("示例学校", "贡磊", "视觉学习第一期", "visual-01", "day01", "第 1 天",
                     "2026-12-06 16:27:28", 0, 100, "needs_manual_review",
                     "本机 Codex 不可用，已跳过 AI 自查提交，等待老师人工复核。",
                     json.dumps([{"type": "runtime_error", "message": "Codex CLI 返回异常。"}],
                                ensure_ascii=False), "stu-gonglei", "up-gonglei-day01",
                     "2026-12-06 16:27:28"))
                conn.commit()
            script = _HERE / "fix_gonglei_day01_staging.py"
            proc = subprocess.run(
                [sys.executable, str(script), str(db), "--confirm"],
                capture_output=True, text=True, encoding="utf-8",
                errors="replace", timeout=60,
            )
            self.assertEqual(
                proc.returncode, 0,
                f"rc={proc.returncode} out={proc.stdout!r} err={proc.stderr!r}")
            row = _row(db, "SELECT score, status, grade_pending_reason FROM review_results"
                           " WHERE student_name = '贡磊'")
            self.assertIsNone(row["score"])
            self.assertEqual(row["status"], "needs_manual_review")
            self.assertEqual(row["grade_pending_reason"], "grader_fault")
            hist = _row(db, "SELECT assignment_key, score, version FROM review_history")
            self.assertEqual(hist["assignment_key"], "visual-01")
            self.assertEqual(hist["score"], 0)


if __name__ == "__main__":
    unittest.main()


@unittest.skipUnless(rsl is not None, "live receiver_server 模块不可导入")
class SnapshotWatchSummaryTests(unittest.TestCase):
    """091：本地导入课快照认账（计时响应 + 提交门禁），托管作业不动。

    fixture 按 2026-12-14 测试身份实测形态：assignment_key = MD stem
    （含 -<sha前10> 后缀），快照 course_id = stem_<hash>、content_key =
    stem_<hash>，items 是以 video_key 为键的 dict，watch_summary 有效
    100% / 位置 100%。全程只读断言：不造心跳行、不回写会话。
    """

    STEM = "黑马C语言_157集_StudyCheck逐集作业_完整修复版_20261213-70275b7588"
    STUDENT = "更新测试1214"
    SCHOOL = "更新测试学校"

    def _summary(self, duration, ratio=1.0, position=1.0):
        return {
            "duration_seconds": duration,
            "effective_watch_seconds": duration * ratio,
            "effective_watch_ratio": ratio,
            "max_position_seconds": duration * position,
            "max_position_ratio": position,
        }

    def _review_db(self, tmp, *, p002_ratio=1.0):
        db = Path(tmp) / "review_results.db"
        rsl.init_db(db)
        snapshot = {
            "progress": {
                "courses": {
                    self.STEM + "_7b7a2cfd10": {
                        "content_key": self.STEM + "_70275b758894",
                        "title": "黑马程序员 C 语言零基础入门到精通｜StudyCheck 逐集作业（157 集完整修复版）",
                        "markdown_path": "D:\\imports\\" + self.STEM + ".md",
                        "items": {
                            "eda9990747": {
                                "video_number": 1, "title": "长标题 p09 核心语法-03-关键字",
                                "day_key": "day01",
                                "url": "https://www.bilibili.com/video/BV1Xa4y1k7LU/?p=9",
                                "completed": True, "watch_summary": self._summary(228.86),
                            },
                            "7cf387daec": {
                                "video_number": 2, "title": "P002 核心语法-04-常量",
                                "day_key": "day01",
                                "url": "https://www.bilibili.com/video/BV1Xa4y1k7LU/?p=10",
                                "completed": True,
                                "watch_summary": self._summary(675.28, ratio=p002_ratio, position=p002_ratio),
                            },
                            "ae35c7924c": {
                                "video_number": 3, "title": "P003 核心语法-05-实型常量细节补充",
                                "day_key": "day01",
                                "url": "https://www.bilibili.com/video/BV1Xa4y1k7LU/?p=11",
                                "completed": False, "watch_summary": self._summary(300.0, ratio=0.5, position=0.5),
                            },
                        },
                    }
                }
            },
            "answer_windows": [],
        }
        with closing(sqlite3.connect(db)) as conn:
            conn.execute(
                """
                CREATE TABLE student_cloud_profiles (
                    identity_key TEXT PRIMARY KEY, student_name TEXT NOT NULL,
                    school_name TEXT NOT NULL, recovery_code_hash TEXT NOT NULL DEFAULT '',
                    snapshot_json TEXT NOT NULL DEFAULT '{}',
                    created_at TEXT NOT NULL DEFAULT '', updated_at TEXT NOT NULL DEFAULT ''
                )
                """
            )
            conn.execute(
                "INSERT INTO student_cloud_profiles (identity_key, student_name, school_name, snapshot_json) VALUES (?, ?, ?, ?)",
                ("k1", self.STUDENT, self.SCHOOL, json.dumps(snapshot, ensure_ascii=False)),
            )
            conn.commit()
        return db

    def _accounts_db(self, tmp, *, managed_title="", managed_id=""):
        db = Path(tmp) / ("accounts-%s.sqlite3" % (managed_id or managed_title or "none"))
        with closing(sqlite3.connect(db)) as conn:
            conn.execute(
                "CREATE TABLE dashboard_assignment (id INTEGER PRIMARY KEY, assignment_id TEXT, title TEXT, school_name TEXT, status TEXT)"
            )
            if managed_title or managed_id:
                conn.execute(
                    "INSERT INTO dashboard_assignment (assignment_id, title, school_name, status) VALUES (?, ?, ?, 'published')",
                    (managed_id or "A-managed00001", managed_title or "托管作业", self.SCHOOL),
                )
            conn.commit()
        return db

    def _view(self, **overrides):
        view = {
            "session_id": "sess-091", "student_id": self.STUDENT,
            "assignment_key": self.STEM, "required_seconds": 676.0,
            "effective_seconds": 198.6, "eligible": False, "status": "active",
        }
        view.update(overrides)
        return view

    def test_timer_view_snapshot_complete_becomes_eligible(self):
        with _tempdir() as d:
            review_db = self._review_db(d)
            accounts_db = self._accounts_db(d)
            view = self._view()
            updated = rsl.apply_snapshot_watch_summary(
                view, review_db_path=review_db, accounts_db_path=accounts_db,
                video_key="7cf387daec",
            )
            self.assertTrue(updated["eligible"])
            self.assertGreaterEqual(updated["effective_seconds"], 676.0)
            self.assertEqual(updated["eligible_source"], "snapshot_watch_summary")
            # 原 view 不被改写（不回写会话口径）。
            self.assertFalse(view["eligible"])
            self.assertEqual(view["effective_seconds"], 198.6)

    def test_timer_view_matches_by_title_and_stem_without_sha_suffix(self):
        with _tempdir() as d:
            review_db = self._review_db(d)
            accounts_db = self._accounts_db(d)
            # video_key 对不上时靠标题核心段匹配（P002 短标题 vs 长标题）。
            by_title = rsl.apply_snapshot_watch_summary(
                self._view(), review_db_path=review_db, accounts_db_path=accounts_db,
                video_key="unknownkey",
                video_title="黑马程序员C语言零基础入门到精通全套视频教程 p10 核心语法-04-常量",
            )
            self.assertTrue(by_title["eligible"])
            # assignment_key 是不带 sha 后缀的原 stem 时，course_id 前缀匹配。
            stem_no_sha = self.STEM.rsplit("-", 1)[0]
            by_stem = rsl.apply_snapshot_watch_summary(
                self._view(assignment_key=stem_no_sha),
                review_db_path=review_db, accounts_db_path=accounts_db,
                video_key="7cf387daec",
            )
            self.assertTrue(by_stem["eligible"])

    def test_timer_view_incomplete_or_unknown_video_not_released(self):
        with _tempdir() as d:
            review_db = self._review_db(d)
            accounts_db = self._accounts_db(d)
            incomplete = rsl.apply_snapshot_watch_summary(
                self._view(required_seconds=255.0),
                review_db_path=review_db, accounts_db_path=accounts_db,
                video_key="ae35c7924c",
            )
            self.assertFalse(incomplete["eligible"])
            self.assertNotIn("eligible_source", incomplete)
            unknown = rsl.apply_snapshot_watch_summary(
                self._view(), review_db_path=review_db, accounts_db_path=accounts_db,
                video_key="deadbeef00", video_title="不存在的视频", video_url="https://example.com/x",
            )
            self.assertFalse(unknown["eligible"])

    def test_timer_view_managed_assignment_not_released(self):
        with _tempdir() as d:
            review_db = self._review_db(d)
            # 托管作业 title 与本地课 stem 同名命中 -> 不走快照。
            accounts_db = self._accounts_db(d, managed_title=self.STEM)
            updated = rsl.apply_snapshot_watch_summary(
                self._view(), review_db_path=review_db, accounts_db_path=accounts_db,
                video_key="7cf387daec",
            )
            self.assertFalse(updated["eligible"])
            # 托管 assignment_id 命中同样不放行。
            managed_by_id = rsl.apply_snapshot_watch_summary(
                self._view(assignment_key="A-managed00001"),
                review_db_path=review_db,
                accounts_db_path=self._accounts_db(d, managed_id="A-managed00001"),
                video_key="7cf387daec",
            )
            self.assertFalse(managed_by_id["eligible"])

    def test_gate_snapshot_releases_local_course(self):
        with _tempdir() as d:
            review_db = self._review_db(d)
            accounts_db = self._accounts_db(d)
            learning_db = Path(d) / "learning_sessions.db"
            gate = rsl.check_watch_time_gate(
                learning_db, student_id=self.STUDENT, student_name=self.STUDENT,
                school_name=self.SCHOOL, assignment_key="70275b7588",
                assignment_name=self.STEM, learning_day_key="day01",
                required_seconds=770.0, review_db_path=review_db,
                accounts_db_path=accounts_db,
                video_keys=["eda9990747", "7cf387daec"],
            )
            self.assertTrue(gate["met"])
            self.assertEqual(gate["reason"], "snapshot_watch_summary")
            self.assertGreaterEqual(gate["effective_seconds"], 770.0)

    def test_gate_snapshot_missing_one_video_still_blocks(self):
        with _tempdir() as d:
            review_db = self._review_db(d)
            accounts_db = self._accounts_db(d)
            gate = rsl.check_watch_time_gate(
                Path(d) / "learning_sessions.db",
                student_id=self.STUDENT, student_name=self.STUDENT,
                school_name=self.SCHOOL, assignment_key="70275b7588",
                assignment_name=self.STEM, learning_day_key="day01",
                required_seconds=100.0, review_db_path=review_db,
                accounts_db_path=accounts_db,
                video_keys=["eda9990747", "ae35c7924c"],
            )
            self.assertFalse(gate["met"])
            self.assertEqual(gate["reason"], "watch_time_insufficient")

    def test_gate_managed_assignment_not_released_by_snapshot(self):
        with _tempdir() as d:
            review_db = self._review_db(d)
            accounts_db = self._accounts_db(d, managed_title=self.STEM)
            gate = rsl.check_watch_time_gate(
                Path(d) / "learning_sessions.db",
                student_id=self.STUDENT, student_name=self.STUDENT,
                school_name=self.SCHOOL, assignment_key="70275b7588",
                assignment_name=self.STEM, learning_day_key="day01",
                required_seconds=100.0, review_db_path=review_db,
                accounts_db_path=accounts_db,
                video_keys=["eda9990747", "7cf387daec"],
            )
            self.assertFalse(gate["met"])
            self.assertEqual(gate["reason"], "watch_time_insufficient")

    def test_save_payload_local_course_snapshot_gate_accepts(self):
        with _tempdir() as d:
            review_db = self._review_db(d)
            accounts_db = self._accounts_db(d)
            payload = _payload(
                upload_id="up-091-local", student_id=self.STUDENT,
                student_name=self.STUDENT, school=self.SCHOOL,
                assignment=self.STEM, day="day01", score=96,
                extra={
                    "answer_window_evidence": [
                        {"video_id": "eda9990747"}, {"video_id": "7cf387daec"},
                    ]
                },
            )
            payload["batch"]["assignment_id"] = "70275b7588"
            stats = rsl.save_payload(
                review_db, payload,
                assignment_policy_db_path=accounts_db,
                learning_db_path=Path(d) / "learning_sessions.db",
                watch_required_seconds=770.0,
            )
            self.assertEqual(stats["accepted_count"], 1)
            self.assertIsNotNone(_row(review_db, "SELECT id FROM review_results"))
