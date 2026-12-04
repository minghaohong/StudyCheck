"""教师设置 → 学生下发 → receiver 诊断/正式入库，全部使用隔离数据库。"""
import sqlite3
import gc
from contextlib import closing
import sys
import tempfile
from pathlib import Path
from datetime import timedelta
from unittest.mock import patch
from django.test import TransactionTestCase
from django.contrib.auth import get_user_model
from django.db import connection
from django.urls import reverse
from django.utils import timezone
from accounts.models import Profile
from dashboard.models import Assignment, StudentDeadline, StudentDeadlineChange
from dashboard import today_board
from dashboard.tests_today_board import _create_review_db, SCHOOL, BOARD_DAY

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "receiver"))
import receiver_server as receiver
import student_flow


class PersonalDeadlineChainTests(TransactionTestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.addCleanup(gc.collect)
        self.root = Path(self.temp.name)
        self.teacher = self.user("teacher", role=Profile.Role.TEACHER)
        self.a = self.user("a", name="甲同学")
        self.b = self.user("b", name="乙同学")
        self.now = timezone.now()
        self.assignment = Assignment.objects.create(
            title="期限验收", school_name="示例学校", created_by=self.teacher,
            status="published", deadline_at=self.now-timedelta(days=1),
        )
        self.url = reverse("teacher-assignment-deadlines", args=[self.assignment.pk])
        self.client.force_login(self.teacher)

    def user(self, username, role=Profile.Role.STUDENT, name=""):
        user = get_user_model().objects.create_user(username)
        user.profile.role = role
        user.profile.school_name = "示例学校"
        user.profile.student_name = name
        user.profile.save()
        return user

    def extend(self):
        value = timezone.localtime(self.now+timedelta(days=2)).strftime("%Y-%m-%dT%H:%M")
        response = self.client.post(self.url, {"student": self.a.profile.pk, "deadline_at": value, "reason": "请假延期"})
        self.assertEqual(response.status_code, 302)
        return StudentDeadline.objects.get().deadline_at

    def export_db(self):
        path = self.root/"accounts.sqlite3"
        with closing(sqlite3.connect(path)) as dest:
            connection.connection.backup(dest)
        return path

    def payload(self, name, upload="upload-a"):
        return {"upload_id":upload,"source":"deadline-test","schema_version":"1.0",
                "batch":{"batch_id":upload,"school_name":"示例学校","assignment_name":self.assignment.title,
                         "assignment_id":self.assignment.assignment_id,"checked_at":self.now.isoformat()},
                "results":[{"student_id":name,"student_name":name,"score":90,"max_score":100,"status":"passed"}]}

    def test_teacher_student_receiver_chain_and_reset(self):
        deadline = self.extend()
        self.assertEqual(StudentDeadlineChange.objects.count(), 1)
        self.client.logout()
        params={"student_id":"甲同学","school_name":"示例学校"}
        response=self.client.get(reverse("api-assignment-list"),params)
        item=response.json()["assignments"][0]
        self.assertEqual(item["deadline_source"],"personal")
        self.assertEqual(item["deadline_at"],deadline.isoformat())
        detail=self.client.get(reverse("api-assignment-detail",args=[self.assignment.assignment_id]),params)
        self.assertEqual(detail.json()["deadline_at"],item["deadline_at"])
        other=self.client.get(reverse("api-assignment-list"),{"student_id":"乙同学","school_name":"示例学校"})
        self.assertEqual(other.json()["assignments"],[])
        db=self.export_db()
        review=self.root/"reviews.db"
        receiver.init_db(review)
        result=receiver.save_payload(review,self.payload("甲同学"),assignment_policy_db_path=db)
        self.assertEqual(result["accepted_count"],1)
        with self.assertRaises(receiver.AssignmentPolicyError):
            receiver.save_payload(review,self.payload("乙同学","upload-b"),assignment_policy_db_path=db)
        diagnosis=student_flow.diagnose(review_db=review,django_db=db,learning_db=None,
            student_id="甲同学",student_name="甲同学",school_name="示例学校",assignment_key=self.assignment.assignment_id)
        self.assertNotIn("ASSIGNMENT_DEADLINE_PASSED",[x["code"] for x in diagnosis["blockers"]])
        self.client.force_login(self.teacher)
        self.client.post(self.url,{"student":self.a.profile.pk,"action":"reset"})
        self.assertFalse(StudentDeadline.objects.exists())
        self.assertEqual(StudentDeadlineChange.objects.count(),2)
        receiver_db=self.export_db()
        with self.assertRaises(receiver.AssignmentPolicyError):
            receiver.save_payload(review,self.payload("甲同学","upload-c"),assignment_policy_db_path=receiver_db)

    def test_other_teacher_student_and_out_of_scope_rejected(self):
        other=self.user("other",role=Profile.Role.TEACHER)
        self.client.force_login(other)
        self.assertEqual(self.client.get(self.url).status_code,403)
        self.client.force_login(self.a)
        self.assertIn(self.client.post(self.url,{"student":self.a.profile.pk}).status_code,(302,403))
        self.client.force_login(self.teacher)
        self.assignment.excluded_students.add(self.a.profile)
        self.client.post(self.url,{"student":self.a.profile.pk,"deadline_at":"2026-12-01T20:00"})
        self.assertFalse(StudentDeadline.objects.exists())

    def test_earlier_deadline_requires_confirmation_and_invalid_does_not_clear(self):
        self.extend()
        original=StudentDeadline.objects.get().deadline_at
        value=timezone.localtime(self.now+timedelta(hours=1)).strftime("%Y-%m-%dT%H:%M")
        response=self.client.post(self.url,{"student":self.a.profile.pk,"deadline_at":value})
        self.assertEqual(response.status_code,200)
        self.assertEqual(StudentDeadline.objects.get().deadline_at,original)
        response=self.client.post(self.url,{"student":self.a.profile.pk,"deadline_at":value,"confirm_earlier":"on"})
        self.assertEqual(response.status_code,302)
        self.assertLess(StudentDeadline.objects.get().deadline_at,original)
        self.client.post(self.url,{"student":self.a.profile.pk,"deadline_at":"wrong"})
        self.assertTrue(StudentDeadline.objects.exists())

    def test_closed_assignment_still_rejects_extended_student(self):
        self.extend()
        self.assignment.status="closed"
        self.assignment.save()
        with self.assertRaises(receiver.AssignmentPolicyError) as caught:
            receiver.ensure_published_assignment_accepts_submission(self.export_db(),"示例学校",self.assignment.assignment_id,"甲同学")
        self.assertEqual(caught.exception.error_code,"ASSIGNMENT_CLOSED")

    def test_exact_deadline_allowed_and_later_rejected(self):
        deadline=self.extend()
        db=self.export_db()
        with patch.object(receiver,"datetime") as clock:
            clock.fromisoformat.side_effect=__import__("datetime").datetime.fromisoformat
            clock.now.return_value=deadline
            receiver.ensure_published_assignment_accepts_submission(db,"示例学校",self.assignment.assignment_id,"甲同学")
            clock.now.return_value=deadline+timedelta(microseconds=1)
            with self.assertRaises(receiver.AssignmentPolicyError):
                receiver.ensure_published_assignment_accepts_submission(db,"示例学校",self.assignment.assignment_id,"甲同学")


class BoardPersonalDeadlineTests(TransactionTestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.addCleanup(gc.collect)
        self.db=Path(self.temp.name)/"reviews.db"
        _create_review_db(self.db,reviews=[
            {"id":1,"student":"甲同学","checked_at":"2026-10-28 22:30:00"},
            {"id":2,"student":"乙同学","checked_at":"2026-10-28 22:30:00"},
        ],submissions=[
            {"id":1,"student":"甲同学","received_at":"2026-10-28 22:30:00","review_result_id":1},
            {"id":2,"student":"乙同学","received_at":"2026-10-28 22:30:00","review_result_id":2},
        ])
        self.override=self.settings(REVIEW_DATABASE_PATH=self.db)
        self.override.enable()
        self.addCleanup(self.override.disable)
        self.admin=get_user_model().objects.create_superuser("admin",password="test")
        self.client.force_login(self.admin)

    def test_board_form_changes_only_one_students_lateness(self):
        board=today_board.collect_boards(BOARD_DAY)[0][0]
        self.assertEqual(board.students["甲同学"].state,today_board.STATE_LATE)
        response=self.client.post(reverse("teacher-today-deadline"),{
            "board_id":board.board_id,"date":BOARD_DAY.isoformat(),"student_name":"甲同学",
            "due_at":"2026-10-28T23:30","reason":"允许延期",
        })
        self.assertEqual(response.status_code,302)
        board=today_board.collect_boards(BOARD_DAY)[0][0]
        self.assertEqual(board.students["甲同学"].state,today_board.STATE_SUBMITTED)
        self.assertEqual(board.students["乙同学"].state,today_board.STATE_LATE)
        page=self.client.get(reverse("teacher-today-detail",args=[board.board_id]),{"date":BOARD_DAY.isoformat()})
        self.assertContains(page,"个人截止时间")
        self.client.post(reverse("teacher-today-deadline"),{
            "board_id":board.board_id,"date":BOARD_DAY.isoformat(),"student_name":"甲同学","action":"reset_personal"})
        board=today_board.collect_boards(BOARD_DAY)[0][0]
        self.assertEqual(board.students["甲同学"].state,today_board.STATE_LATE)
