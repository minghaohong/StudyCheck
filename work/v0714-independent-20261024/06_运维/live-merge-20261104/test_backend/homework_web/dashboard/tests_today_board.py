# -*- coding: utf-8 -*-
"""今日看板的判定口径：迟交、请假必须锚在「作业自己的那一天」。

这一批用例是补一个真实缺陷的窟窿：旧实现把默认截止时间算成
``_due_default(今天)``，请假也只查 ``leave_date=今天``。于是同一批数据
隔一天再打开，昨天「3 人迟交、1 人请假」会变成「0 人迟交、0 人请假、
未交多 1 人」——同一份作业的判定结果会自己随时间漂移。

在此之前 ``STATE_LATE``、``leave_date``、``due_at`` 三个词在这份测试里
是零覆盖，所以漂了很久没人发现。
"""

import sqlite3
import tempfile
from datetime import date, datetime
from pathlib import Path

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from accounts.models import Profile
from dashboard import assignment_names, today_board
from dashboard.models import BoardDeadline, BoardSetting, BoardStudent, StudentLeave

ASSIGNMENT = "Codex课程完整实施手册_V11_第1周_自由安排_20261025-b0fb59c373"
DAY_KEY = "day01"
DAY_LABEL = "第 1 周 第 1 天"
SCHOOL = "广州新华学院"
BOARD_DAY = date(2026, 10, 28)


def _create_review_db(path: Path, reviews=(), submissions=(), profiles=()) -> None:
    """造一份和 ``review_results.sqlite3`` 同构的最小库，只放本模块读的三张表。"""
    connection = sqlite3.connect(str(path))
    try:
        connection.executescript(
            """
            CREATE TABLE review_results (
                id INTEGER PRIMARY KEY, school_name TEXT, student_name TEXT,
                assignment_name TEXT, assignment_key TEXT, learning_day_key TEXT,
                learning_day_label TEXT, score REAL, max_score REAL, status TEXT,
                checked_at TEXT
            );
            CREATE TABLE submissions (
                id INTEGER PRIMARY KEY, school_name TEXT, student_name TEXT,
                assignment_key TEXT, learning_day_key TEXT, received_at TEXT,
                version INTEGER, review_result_id INTEGER
            );
            CREATE TABLE student_cloud_profiles (
                student_name TEXT, school_name TEXT, snapshot_json TEXT, updated_at TEXT
            );
            """
        )
        for row in reviews:
            connection.execute(
                "INSERT INTO review_results (id, school_name, student_name, assignment_name, "
                "assignment_key, learning_day_key, learning_day_label, score, max_score, "
                "status, checked_at) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                (
                    row["id"], row.get("school", SCHOOL), row["student"], ASSIGNMENT,
                    row.get("assignment_key", "local-" + row["student"]), DAY_KEY, DAY_LABEL,
                    row.get("score"), row.get("max_score"), row.get("status", "passed"),
                    row.get("checked_at"),
                ),
            )
        for row in submissions:
            connection.execute(
                "INSERT INTO submissions (id, school_name, student_name, assignment_key, "
                "learning_day_key, received_at, version, review_result_id) "
                "VALUES (?,?,?,?,?,?,?,?)",
                (
                    row["id"], row.get("school", SCHOOL), row["student"],
                    row.get("assignment_key", "local-" + row["student"]), DAY_KEY,
                    row["received_at"], row.get("version", 1), row.get("review_result_id"),
                ),
            )
        for row in profiles:
            connection.execute(
                "INSERT INTO student_cloud_profiles (student_name, school_name, snapshot_json, "
                "updated_at) VALUES (?,?,?,?)",
                (row["student"], row.get("school", SCHOOL), row["snapshot"], row["updated_at"]),
            )
        connection.commit()
    finally:
        connection.close()


class TodayBoardAnchorTests(TestCase):
    """迟交 / 请假的判定不随「今天」漂移。"""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.db_path = Path(self._tmp.name) / "review_results.sqlite3"
        self._override = self.settings(REVIEW_DATABASE_PATH=str(self.db_path))
        self._override.enable()
        self.addCleanup(self._override.disable)
        self.board_key = f"{assignment_names.normalize_assignment_name(ASSIGNMENT)}|{DAY_KEY}"

    # ------------------------------------------------------------ 造数据

    def _build(self, extra_reviews=(), extra_submissions=(), profiles=()):
        """默认场景：2 人交（1 人按时 1 人迟交）、1 人空着、1 人请假。"""
        reviews = [
            {"id": 1, "student": "张三", "score": 90, "max_score": 100,
             "checked_at": "2026-10-28T21:20:00+08:00"},
            {"id": 2, "student": "李四", "score": 80, "max_score": 100,
             "checked_at": "2026-10-28T23:50:00+08:00"},
        ]
        submissions = [
            {"id": 1, "student": "张三", "received_at": "2026-10-28 21:00:00", "review_result_id": 1},
            {"id": 2, "student": "李四", "received_at": "2026-10-28 23:30:00", "review_result_id": 2},
        ]
        _create_review_db(
            self.db_path,
            reviews=list(reviews) + list(extra_reviews),
            submissions=list(submissions) + list(extra_submissions),
            profiles=profiles,
        )

    def _seed_roster(self, names=("张三", "李四", "王五", "赵六")):
        for name in names:
            BoardStudent.objects.create(board_key=self.board_key, student_name=name, school_name=SCHOOL)
        # 名单建立日固定下来（auto_now_add 写的是真实今天，测试里必须钉死）。
        BoardStudent.objects.filter(board_key=self.board_key).update(
            created_at=timezone.make_aware(datetime(2026, 10, 28, 9, 0))
        )
        BoardSetting.objects.create(
            board_key=self.board_key, board_label="V11 自由安排", kind=BoardSetting.Kind.FORMAL
        )

    def _board(self, reference=None):
        boards, _dates, _fallback = today_board.collect_boards(reference)
        for board in boards:
            if "V11" in board.title or "V11" in board.key:
                return board
        self.fail(f"{reference} 没有找到 V11 看板，实际有：{[b.title for b in boards]}")

    def _snapshot(self, board):
        return {
            "total": board.total,
            "submitted": board.submitted,
            "on_time": board.on_time,
            "late": board.late,
            "leave": board.leave,
            "missing": board.missing,
            "late_names": tuple(board.late_names),
            "leave_names": tuple(item.name for item in board.by_state(today_board.STATE_LEAVE)),
        }

    # ------------------------------------------------------------ 核心回归

    def test_counts_do_not_drift_when_viewed_on_later_days(self):
        """同一天提交、隔天再看，迟交和请假的人数必须一样。"""
        self._build()
        self._seed_roster()
        StudentLeave.objects.create(
            school_name=SCHOOL, student_name="赵六", leave_date=BOARD_DAY,
            kind=StudentLeave.Kind.PERSONAL, reason="发烧",
        )

        expected = {
            "total": 4, "submitted": 2, "on_time": 1, "late": 1,
            "leave": 1, "missing": 1, "late_names": ("李四",), "leave_names": ("赵六",),
        }
        for reference in (date(2026, 10, 28), date(2026, 10, 29), date(2026, 11, 5)):
            with self.subTest(reference=reference):
                self.assertEqual(self._snapshot(self._board(reference)), expected)

    def test_default_deadline_falls_on_board_day(self):
        """默认截止时间取判定日 22:00，而不是「打开页面那天」22:00。"""
        self._build()
        self._seed_roster()

        board = self._board(date(2026, 10, 29))
        self.assertTrue(board.due_is_default)
        self.assertEqual(board.anchor_date, BOARD_DAY)
        due = timezone.localtime(board.due_at)
        self.assertEqual((due.date(), due.hour), (BOARD_DAY, 22))

    def test_explicit_deadline_still_wins(self):
        """老师手工设的截止时间优先于判定日兜底。"""
        self._build()
        self._seed_roster()
        BoardDeadline.objects.create(
            board_key=self.board_key,
            due_at=timezone.make_aware(datetime(2026, 10, 29, 12, 0)),
        )

        board = self._board(date(2026, 10, 29))
        self.assertFalse(board.due_is_default)
        self.assertEqual(board.late, 0, "10-28 23:30 早于 10-29 12:00，应算按时")
        self.assertEqual(board.on_time, 2)

    def test_leave_from_another_day_does_not_apply(self):
        """请的是别的日子，就不该在这一天的看板上算请假，也不该凭空消失。"""
        self._build()
        self._seed_roster()
        StudentLeave.objects.create(
            school_name=SCHOOL, student_name="赵六", leave_date=date(2026, 10, 29),
            kind=StudentLeave.Kind.SICK,
        )

        board = self._board(date(2026, 10, 29))
        self.assertEqual(board.leave, 0)
        self.assertIn("赵六", board.missing_names, "不是这天的请假，仍应计入未交")

    def test_progress_sync_day_does_not_move_the_anchor(self):
        """学习档案的同步时间不参与定锚点，否则课程认领带回旧日期会把全组算成迟交。"""
        snapshot = {
            "progress": {
                "courses": {
                    ASSIGNMENT + "_48c6e8b66e": {"title": ASSIGNMENT, "items": {}},
                }
            }
        }
        self._build(
            profiles=[{"student": "王五", "snapshot": _json(snapshot), "updated_at": "2026-10-20 08:00:00"}]
        )
        self._seed_roster()

        board = self._board(date(2026, 10, 29))
        self.assertEqual(board.anchor_date, BOARD_DAY)
        self.assertEqual(board.late, 1)
        self.assertEqual(board.due_at and timezone.localtime(board.due_at).date(), BOARD_DAY)

    def test_roster_only_board_uses_roster_creation_day(self):
        """还没人交的看板，按名单建立那天定判定日，不能每天往后漂。"""
        self._build()
        self._seed_roster(names=("王五",))
        # 名单建立日固定在 10-27：不能被「今天」或 10-28 的提交时间顶掉。
        BoardStudent.objects.filter(board_key=self.board_key).update(
            created_at=timezone.make_aware(datetime(2026, 10, 27, 9, 0))
        )

        for reference in (date(2026, 10, 29), date(2026, 11, 10)):
            with self.subTest(reference=reference):
                board = self._board(reference)
                self.assertEqual(board.anchor_date, date(2026, 10, 27))
                self.assertEqual(timezone.localtime(board.due_at).date(), date(2026, 10, 27))
                self.assertEqual(board.missing_names, ["王五"])

    # ------------------------------------------------------------ 页面行为

    def test_cohort_board_uses_busiest_day(self):
        """没有名单时按提交最集中的那天定判定日：个别人提前交，不该把全班判成迟交。"""
        self._build(
            extra_submissions=[
                {"id": 11, "student": "甲", "received_at": "2026-10-25 10:00:00", "assignment_key": "local-张三"},
                {"id": 12, "student": "乙", "received_at": "2026-10-25 11:00:00", "assignment_key": "local-张三"},
                {"id": 13, "student": "丙", "received_at": "2026-10-28 10:00:00", "assignment_key": "local-张三"},
                {"id": 14, "student": "丁", "received_at": "2026-10-28 11:00:00", "assignment_key": "local-张三"},
            ]
        )

        board = self._board(date(2026, 10, 29))
        self.assertEqual(board.roster_source, "cohort")
        self.assertEqual(board.anchor_date, date(2026, 10, 28))
        # 只有 10-28 23:30 的李四迟交；10-25 提前交的甲乙都算按时。
        self.assertEqual(board.late_names, ["李四"])
        self.assertEqual(board.total, 6)

    def test_busiest_day_uses_real_counts_not_distinct_days(self):
        """众数必须数「次数」，不能只数「出现过哪几天」。

        基线数据在 10-28 已有 4 条证据（2 条评审 + 2 条提交）。这里再造 5 条
        10-26 的提交，让 10-26 成为真正最密集的一天。旧实现用 set 收集日期，
        Counter 里每天都是 1，众数退化成「取更晚那天」→ 锚点错到 10-28，
        10-26 交过的人反而全被判迟交。
        """
        self._build(
            extra_submissions=[
                {"id": 21, "student": "甲", "received_at": "2026-10-26 09:00:00", "assignment_key": "local-张三"},
                {"id": 22, "student": "乙", "received_at": "2026-10-26 10:00:00", "assignment_key": "local-张三"},
                {"id": 23, "student": "丙", "received_at": "2026-10-26 11:00:00", "assignment_key": "local-张三"},
                {"id": 24, "student": "丁", "received_at": "2026-10-26 12:00:00", "assignment_key": "local-张三"},
                {"id": 25, "student": "戊", "received_at": "2026-10-26 13:00:00", "assignment_key": "local-张三"},
            ]
        )

        board = self._board(date(2026, 10, 29))
        self.assertEqual(board.total, 7, "5 条补交必须挂到同一个看板上，否则这条用例测不到锚点")
        self.assertEqual(board.anchor_date, date(2026, 10, 26), "应当锚在提交最密集的那天")

    def test_leave_form_defaults_to_board_day(self):
        """在历史看板上点请假，默认记到那一天，而不是记到今天。"""
        self._build()
        self._seed_roster()
        User = get_user_model()
        teacher = User.objects.create_user("board_teacher", password="ExamplePass2026!")
        profile = teacher.profile
        profile.role = Profile.Role.TEACHER
        profile.school_name = SCHOOL
        profile.student_name = "洪老师"
        profile.save(update_fields=("role", "school_name", "student_name"))
        self.client.force_login(teacher)

        board = self._board(date(2026, 10, 29))
        response = self.client.post(
            reverse("teacher-today-leave-add"),
            {
                "board_id": board.board_id,
                "date": "2026-10-29",
                "student_name": "王五",
                "kind": StudentLeave.Kind.PERSONAL,
            },
        )
        self.assertEqual(response.status_code, 302)
        leave = StudentLeave.objects.get(student_name="王五")
        self.assertEqual(leave.leave_date, BOARD_DAY)

    def test_detail_page_shows_anchor_day(self):
        self._build()
        self._seed_roster()
        User = get_user_model()
        teacher = User.objects.create_user("board_teacher2", password="ExamplePass2026!")
        profile = teacher.profile
        profile.role = Profile.Role.TEACHER
        profile.school_name = SCHOOL
        profile.student_name = "洪老师"
        profile.save(update_fields=("role", "school_name", "student_name"))
        self.client.force_login(teacher)

        board = self._board(date(2026, 10, 29))
        response = self.client.get(
            reverse("teacher-today-detail", args=[board.board_id]), {"date": "2026-10-29"}
        )
        self.assertEqual(response.status_code, 200)
        body = response.content.decode("utf-8")
        self.assertIn("判定日 10-28", body)
        self.assertIn("10-28 22:00（默认）", body)

    def test_detail_page_submission_link_uses_review_record_id(self):
        """「看提交」必须用 ``review_results.id``，不能用 ``submissions.id``。

        这是线上真实故障：台账行号（submissions.id）比评审记录号
        （review_results.id）跑得快，看板详情页把台账行号塞进
        ``/submissions/<id>/``，``get_record()`` 在评审表里查不到 → 整页 404。
        两个 id 空间在这里故意错开（台账 153 / 评审 150），链到台账号必 404。
        """
        self._build(
            extra_submissions=[
                {"id": 153, "student": "王五", "received_at": "2026-10-28 20:10:00",
                 "review_result_id": 150},
            ],
            extra_reviews=[
                {"id": 150, "student": "王五", "score": 70, "max_score": 100,
                 "checked_at": "2026-10-28T20:30:00+08:00"},
            ],
        )
        self._seed_roster()
        User = get_user_model()
        teacher = User.objects.create_user("board_teacher3", password="ExamplePass2026!")
        profile = teacher.profile
        profile.role = Profile.Role.TEACHER
        profile.school_name = SCHOOL
        profile.student_name = "洪老师"
        profile.save(update_fields=("role", "school_name", "student_name"))
        self.client.force_login(teacher)

        board = self._board(date(2026, 10, 29))
        detail_url = reverse("teacher-today-detail", args=[board.board_id])

        # 数据层：台账号与评审号是不同的两个数
        student = next(item for item in board.students.values() if item.name == "王五")
        self.assertEqual(student.row_id, 153)
        self.assertEqual(student.record_id, 150)

        response = self.client.get(detail_url, {"date": "2026-10-29"})
        self.assertEqual(response.status_code, 200)
        body = response.content.decode("utf-8")
        self.assertIn(reverse("submission-detail", args=[150]), body)
        self.assertNotIn(reverse("submission-detail", args=[153]), body)

        # 点进去必须是 200，不是 404
        detail = self.client.get(reverse("submission-detail", args=[150]))
        self.assertEqual(detail.status_code, 200)

    def test_submission_without_review_record_has_no_broken_link(self):
        """最新一次提交还没生成评审记录时，不渲染一个必然 404 的按钮。

        真实场景：同一学生重交了一版，评审还在排队（``review_result_id`` 为空）。
        此时不能沿用更早那版的记录号，也不该给一个 404 的入口。
        """
        self._build(
            extra_reviews=[
                {"id": 149, "student": "王五", "score": 60, "max_score": 100,
                 "checked_at": "2026-10-28T20:00:00+08:00"},
            ],
            extra_submissions=[
                {"id": 152, "student": "王五", "received_at": "2026-10-28 19:55:00",
                 "review_result_id": 149},
                {"id": 153, "student": "王五", "received_at": "2026-10-28 20:10:00",
                 "review_result_id": None},
            ],
        )
        self._seed_roster()
        User = get_user_model()
        teacher = User.objects.create_user("board_teacher4", password="ExamplePass2026!")
        profile = teacher.profile
        profile.role = Profile.Role.TEACHER
        profile.school_name = SCHOOL
        profile.student_name = "洪老师"
        profile.save(update_fields=("role", "school_name", "student_name"))
        self.client.force_login(teacher)

        board = self._board(date(2026, 10, 29))
        response = self.client.get(
            reverse("teacher-today-detail", args=[board.board_id]), {"date": "2026-10-29"}
        )
        self.assertEqual(response.status_code, 200)
        body = response.content.decode("utf-8")
        self.assertNotIn(reverse("submission-detail", args=[153]), body)
        self.assertIn("待生成评审记录", body)


def _json(data) -> str:
    import json

    return json.dumps(data, ensure_ascii=False)
