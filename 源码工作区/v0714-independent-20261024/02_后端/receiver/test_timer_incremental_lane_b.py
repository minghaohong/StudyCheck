# -*- coding: utf-8 -*-
"""Lane B 增量计时判定等价 + 并发回归（2026-12-14）。

增量落库（apply_heartbeat 只判上一跳->本跳 + checkpoint）必须与旧
全量 evaluate_effective_seconds 在同一心跳序列上等价，含单日上限
跨北京时间零点、位置冻结、repeat 轮次、seek、暂停、空档、倍速。
旧会话（无 checkpoint、历史由旧全量写回）首次心跳推导后继续等价。
并发心跳不得再抛 database is locked。

只依赖标准库 unittest，receiver 目录内：
    python -m unittest test_timer_incremental_lane_b -v
全部造数据，无真实学生信息。
"""
from __future__ import annotations

import json
import random
import sqlite3
import sys
import tempfile
import threading
import unittest
from dataclasses import replace
from pathlib import Path

_HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(_HERE))

import timer_store as ts  # noqa: E402

# 北京时间 2026-12-14 23:58:00 = UTC 15:58
BASE = 1797254280.0


def make_db(tmp: str, params: dict | None = None) -> Path:
    db = Path(tmp) / "learning_sessions.db"
    if params is not None:
        (Path(tmp) / "timer_decision_config.json").write_text(
            json.dumps({"params": params}), encoding="utf-8"
        )
    return db


def beat(db, sid, seq, t, *, pos, fg=True, playing=True, interaction=None,
         speed=None, seek=False, segment_id="", watch_id="0", student="造数据甲"):
    return ts.apply_heartbeat(
        db, sid, student_id=student, position_seconds=pos,
        foreground=fg, playing=playing, client_timestamp=t,
        heartbeat_seq=seq, now=t, interaction_ok=interaction,
        speed=speed, seek=seek, segment_id=segment_id, watch_id=watch_id,
    )


def facts_of(seq_beats, student="造数据甲", sid="s"):
    facts = []
    for b in seq_beats:
        facts.append({
            "timestamp": b["t"], "foreground": b.get("fg", True),
            "playing": b.get("playing", True),
            "position_seconds": b["pos"], "client_timestamp": b["t"],
            "heartbeat_seq": b["seq"],
            "interaction_ok": b.get("interaction"),
            "speed": b.get("speed"), "seek": b.get("seek", False),
            "window_id": "", "segment_id": b.get("segment_id", ""),
            "watch_id": b.get("watch_id", "0"), "supervision_mode": "",
            "student_id": student, "session_id": sid,
        })
    return facts


class IncrementalEquivalenceTests(unittest.TestCase):
    def run_sequence(self, beats, params=None):
        tmp = tempfile.mkdtemp()
        db = make_db(tmp, params)
        sess = ts.create_session(
            db, student_id="造数据甲", required_seconds=10**9,
            assignment_key="lane-b-test", now=beats[0]["t"],
        )
        sid = sess["session_id"]
        view = None
        for b in beats:
            view = beat(db, sid, b["seq"], b["t"], pos=b["pos"],
                        fg=b.get("fg", True), playing=b.get("playing", True),
                        interaction=b.get("interaction"), speed=b.get("speed"),
                        seek=b.get("seek", False),
                        segment_id=b.get("segment_id", ""),
                        watch_id=b.get("watch_id", "0"))
        p = ts.effective_params(db)
        full = ts.evaluate_effective_seconds(
            facts_of(beats, sid=sid),
            params=replace(p, missing_field_policy="lenient"),
        )
        self.assertAlmostEqual(
            view["effective_seconds"], full.effective_seconds, places=3,
            msg=f"incremental={view['effective_seconds']} full={full.effective_seconds}",
        )
        # 每跳 accepted/effective_delta 与全量逐段一致
        conn = sqlite3.connect(db)
        rows = conn.execute(
            "SELECT heartbeat_seq, accepted, effective_delta FROM learning_heartbeats"
            " ORDER BY heartbeat_seq"
        ).fetchall()
        conn.close()
        seg_by_end = {}
        for seg in full.segments:
            if not seg.segment_key.startswith("dropped:"):
                seg_by_end[seg.end_ts] = seg
        for b, (seq, accepted, delta) in zip(beats, rows):
            seg = seg_by_end.get(b["t"])
            if seg is None:
                self.assertEqual(accepted, 0, f"seq={seq} first beat")
            else:
                self.assertEqual(bool(accepted), seg.counted, f"seq={seq}")
                self.assertAlmostEqual(
                    delta, seg.delta if seg.counted else 0.0, places=6,
                    msg=f"seq={seq}",
                )
        return db, sid, view

    def test_play_pause_gap_seek_backward(self):
        beats = []
        t, pos = BASE, 0.0
        for i in range(6):
            beats.append({"seq": i + 1, "t": t, "pos": pos})
            t += 5; pos += 5
        beats.append({"seq": 7, "t": t, "pos": pos, "playing": False}); t += 5
        beats.append({"seq": 8, "t": t, "pos": pos}); t += 60; pos += 5  # 空档
        beats.append({"seq": 9, "t": t, "pos": pos}); t += 5; pos -= 20  # 倒退
        beats.append({"seq": 10, "t": t, "pos": pos}); t += 5; pos += 5
        beats.append({"seq": 11, "t": t, "pos": pos, "seek": True}); t += 5; pos += 5
        beats.append({"seq": 12, "t": t, "pos": pos, "fg": False}); t += 5; pos += 5
        beats.append({"seq": 13, "t": t, "pos": pos})
        self.run_sequence(beats)

    def test_freeze_then_recover(self):
        beats = []
        t, pos = BASE, 100.0
        for i in range(40):  # 位置冻结 5s/跳，窗口 30s 后不计
            beats.append({"seq": i + 1, "t": t, "pos": pos})
            t += 5
        for i in range(40, 48):  # 恢复推进
            pos += 5
            beats.append({"seq": i + 1, "t": t, "pos": pos})
            t += 5
        self.run_sequence(beats, params={"position_freeze_window_seconds": 30.0})

    def test_daily_cap_across_beijing_midnight(self):
        # BASE = 北京时间 23:58，上限 90 秒：午夜前计满后不计，过零点恢复
        beats = []
        t, pos = BASE, 0.0
        for i in range(50):
            beats.append({"seq": i + 1, "t": t, "pos": pos})
            t += 5; pos += 5
        self.run_sequence(beats, params={"daily_cap_seconds": 90.0})

    def test_repeat_limit_segment_watch(self):
        beats = []
        t = BASE
        seq = 0
        for watch in ("0", "1", "2", "3"):
            pos = 0.0
            for _ in range(4):
                seq += 1
                beats.append({"seq": seq, "t": t, "pos": pos,
                              "segment_id": "segA", "watch_id": watch})
                t += 5; pos += 5
            # 换段间隔跳（位置推进避免冻结干扰）
            seq += 1
            beats.append({"seq": seq, "t": t, "pos": 500.0,
                          "segment_id": "segB", "watch_id": watch})
            t += 5
        self.run_sequence(beats, params={"max_repeat_per_segment": 2})

    def test_speed_and_interaction_explicit_bad(self):
        beats = []
        t, pos = BASE, 0.0
        for i in range(10):
            b = {"seq": i + 1, "t": t, "pos": pos}
            if i in (3, 4):
                b["speed"] = 3.0
            if i == 6:
                b["interaction"] = False
            beats.append(b)
            t += 5; pos += 5
        self.run_sequence(beats)

    def test_random_sequences(self):
        rng = random.Random(20261214)
        for trial in range(6):
            beats = []
            t, pos = BASE + trial * 100000, 0.0
            for i in range(120):
                b = {"seq": i + 1, "t": t, "pos": max(pos, 0.0)}
                r = rng.random()
                if r < 0.08:
                    b["playing"] = False
                elif r < 0.12:
                    b["fg"] = False
                elif r < 0.16:
                    b["seek"] = True
                elif r < 0.20:
                    b["speed"] = 2.5
                beats.append(b)
                t += rng.choice([3, 5, 5, 7, 10, 45])
                pos += rng.choice([0, 0, 3, 5, 5, 8, -15])
                pos = max(pos, 0.0)
            self.run_sequence(beats, params={
                "position_freeze_window_seconds": 40.0,
                "daily_cap_seconds": 300.0,
            })

    def test_replay_idempotent_and_checkpoint_saved(self):
        tmp = tempfile.mkdtemp()
        db = make_db(tmp)
        sess = ts.create_session(db, student_id="造数据甲",
                                 required_seconds=100, now=BASE)
        sid = sess["session_id"]
        beat(db, sid, 1, BASE, pos=0)
        v = beat(db, sid, 2, BASE + 5, pos=5)
        self.assertEqual(v["effective_seconds"], 5.0)
        v2 = beat(db, sid, 2, BASE + 5, pos=5)  # 重放
        self.assertEqual(v2["effective_seconds"], 5.0)
        conn = sqlite3.connect(db)
        state = conn.execute(
            "SELECT sc33_inc_state FROM learning_sessions WHERE session_id=?",
            (sid,),
        ).fetchone()[0]
        mode = conn.execute(
            "PRAGMA journal_mode").fetchone()[0]
        conn.close()
        self.assertIn('"v":1', state)
        self.assertEqual(mode.lower(), "wal")


class LegacySessionDerivationTests(unittest.TestCase):
    """旧会话：历史心跳由旧全量逻辑写回、无 checkpoint，新代码接手。"""

    def seed_legacy(self, db, sid, beats, params):
        # 用全量 evaluate 模拟旧写回：accepted/reason/effective_delta/effective
        p = ts.effective_params(db)
        full = ts.evaluate_effective_seconds(
            facts_of(beats, sid=sid),
            params=replace(p, missing_field_policy="lenient"),
        )
        seg_by_end = {s.end_ts: s for s in full.segments
                      if not s.segment_key.startswith("dropped:")}
        conn = ts._connect(db)
        for b in beats:
            seg = seg_by_end.get(b["t"])
            if seg is None:
                accepted, reason, delta = 0, "session_start", 0.0
            else:
                accepted = 1 if seg.counted else 0
                reason = "accepted" if seg.counted else next(
                    (r for r in seg.reasons if r != "accepted"), "not_counted")
                delta = seg.delta if seg.counted else 0.0
            conn.execute(
                """INSERT INTO learning_heartbeats (
                       session_id, received_at, server_epoch, client_timestamp,
                       heartbeat_seq, video_key, position_seconds, foreground,
                       playing, accepted, reason, effective_delta,
                       sc33_interaction_ok, sc33_speed, sc33_seek,
                       sc33_window_id, sc33_segment_id, sc33_watch_id,
                       supervision_mode, client_version, sc33_audit)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (sid, ts.iso_now(b["t"]), b["t"], b["t"], b["seq"], "",
                 b["pos"], 1 if b.get("fg", True) else 0,
                 1 if b.get("playing", True) else 0, accepted, reason, delta,
                 None if b.get("interaction") is None else int(b["interaction"]),
                 b.get("speed"), 1 if b.get("seek") else 0, "",
                 b.get("segment_id", ""), b.get("watch_id", "0"), "", "", ""),
            )
        conn.execute(
            "UPDATE learning_sessions SET effective_seconds=?, sc33_inc_state=''"
            " WHERE session_id=?",
            (full.effective_seconds, sid),
        )
        conn.commit()
        conn.close()
        return full.effective_seconds

    def test_legacy_freeze_and_daily_and_repeat_continue(self):
        params = {"position_freeze_window_seconds": 30.0,
                  "daily_cap_seconds": 100000.0, "max_repeat_per_segment": 2}
        tmp = tempfile.mkdtemp()
        db = make_db(tmp, params)
        sess = ts.create_session(db, student_id="造数据甲",
                                 required_seconds=10**9, now=BASE)
        sid = sess["session_id"]
        # 历史：先正常推进，再冻结 60 秒（已进冻结不计区）
        beats, t, pos = [], BASE, 0.0
        for i in range(4):
            beats.append({"seq": i + 1, "t": t, "pos": pos,
                          "segment_id": "segA", "watch_id": "0"})
            t += 5; pos += 5
        for i in range(4, 18):
            beats.append({"seq": i + 1, "t": t, "pos": pos,
                          "segment_id": "segA", "watch_id": "0"})
            t += 5
        self.seed_legacy(db, sid, beats, params)
        # 新代码接手：继续冻结 3 跳（仍不计），再恢复推进 4 跳
        more = []
        seq = len(beats)
        for _ in range(3):
            seq += 1
            more.append({"seq": seq, "t": t, "pos": pos,
                         "segment_id": "segA", "watch_id": "0"})
            t += 5
        for _ in range(4):
            seq += 1; pos += 5
            more.append({"seq": seq, "t": t, "pos": pos,
                         "segment_id": "segA", "watch_id": "0"})
            t += 5
        view = None
        for b in more:
            view = beat(db, sid, b["seq"], b["t"], pos=b["pos"],
                        segment_id="segA", watch_id="0")
        p = ts.effective_params(db)
        full = ts.evaluate_effective_seconds(
            facts_of(beats + more, sid=sid),
            params=replace(p, missing_field_policy="lenient"),
        )
        self.assertAlmostEqual(view["effective_seconds"],
                               full.effective_seconds, places=3)


class ConcurrencyTests(unittest.TestCase):
    def test_concurrent_heartbeats_no_locked(self):
        tmp = tempfile.mkdtemp()
        db = make_db(tmp)
        sids = []
        for n in range(8):
            sess = ts.create_session(db, student_id=f"造数据{n}",
                                     required_seconds=10**9, now=BASE)
            sids.append((f"造数据{n}", sess["session_id"]))
            beat(db, sess["session_id"], 1, BASE, pos=0, student=f"造数据{n}")
        errors = []

        def worker(student, sid):
            try:
                for i in range(2, 42):
                    beat(db, sid, i, BASE + i * 5, pos=i * 5, student=student)
            except Exception as exc:  # noqa: BLE001
                errors.append(repr(exc))

        threads = [threading.Thread(target=worker, args=s) for s in sids]
        for th in threads:
            th.start()
        for th in threads:
            th.join()
        self.assertEqual(errors, [])
        for student, sid in sids:
            view = ts.get_session(db, sid, student_id=student)
            self.assertEqual(view["effective_seconds"], 205.0)


if __name__ == "__main__":
    unittest.main()
