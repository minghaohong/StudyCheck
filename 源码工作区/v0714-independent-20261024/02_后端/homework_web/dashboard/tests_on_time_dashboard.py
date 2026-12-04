"""学生分析 HTTP 接口：真实规则/只读来源/个人延期/空态/证据缺失。"""
import gc
import os
import sys
import json
import hashlib
import sqlite3
import tempfile
from pathlib import Path
from contextlib import closing
from datetime import timedelta
from unittest.mock import patch
from django.test import TransactionTestCase
from django.contrib.auth import get_user_model
from django.utils import timezone
from django.urls import reverse
from accounts.models import Profile
from dashboard.models import Assignment
from dashboard.deadlines import save_override
from dashboard import on_time_dashboard
sys.path.insert(0,str(Path(__file__).resolve().parents[2]/"receiver"))
import receiver_server as receiver
import timer_store


class StudentInsightsTests(TransactionTestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup);self.addCleanup(gc.collect)
        self.root=Path(self.temp.name)
        self.review=self.root/"reviews.db";self.learning=self.root/"learning.db";self.lineage=self.root/"lineage.json"
        receiver.init_db(self.review)
        with closing(timer_store._connect(self.learning)) as conn:conn.commit()
        self.student=get_user_model().objects.create_user("insights-student")
        self.student.profile.school_name="示例学校";self.student.profile.student_name="测试同学";self.student.profile.save()
        self.teacher=get_user_model().objects.create_user("insights-teacher")
        self.teacher.profile.role=Profile.Role.TEACHER;self.teacher.profile.save()
        self.now=timezone.now();self.due=self.now-timedelta(hours=1)
        self.lineage.write_text(json.dumps({"schema":1,"students":[{"name":"测试同学","school":"示例学校",
            "lineage_id":"fixture","episodes":[{"key":"fixture-video","duration_seconds":100}]}]}),encoding="utf-8")
        self.override=self.settings(REVIEW_DATABASE_PATH=self.review,ON_TIME_LEARNING_DATABASE_PATH=self.learning,
                                   PERSONAL_LINEAGE_MANIFEST_PATH=self.lineage)
        self.override.enable();self.addCleanup(self.override.disable)

    def assignment(self,title="课程实验 A",deadline=None):
        return Assignment.objects.create(title=title,school_name="示例学校",created_by=self.teacher,
                                         status="published",deadline_at=deadline or self.due)

    def submit(self,assignment,received):
        payload={"upload_id":"insight-"+assignment.assignment_id,"source":"test","schema_version":"1.0",
            "batch":{"batch_id":"fixture","school_name":"示例学校","assignment_name":assignment.title,
                     "assignment_id":assignment.assignment_id,"checked_at":"2001-01-01T00:00:00+00:00"},
            "results":[{"student_id":"测试同学","student_name":"测试同学","score":95,"max_score":100,"status":"passed"}]}
        with patch.object(receiver,"now_text",return_value=received.isoformat()):receiver.save_payload(self.review,payload)

    def watch(self,at,effective=85,position=90,accepted=1):
        with closing(timer_store._connect(self.learning)) as conn,conn:
            conn.execute("INSERT OR IGNORE INTO learning_sessions(session_id,student_id,required_seconds,server_started_at,created_at) VALUES(?,?,?,?,?)",
                         ("fixture-session","测试同学",0,at.isoformat(),at.isoformat()))
            seq=conn.execute("SELECT COUNT(*) FROM learning_heartbeats").fetchone()[0]+1
            conn.execute("INSERT INTO learning_heartbeats(session_id,received_at,server_epoch,client_timestamp,heartbeat_seq,video_key,position_seconds,foreground,playing,accepted,effective_delta) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                         ("fixture-session",at.isoformat(),at.timestamp(),0,seq,"fixture-video",position,1,1,accepted,effective))

    def get(self):
        response=self.client.get(reverse("api-student-insights"),{"student_id":"测试同学","school_name":"示例学校"})
        self.assertEqual(response.status_code,200)
        return response.json()["data"]

    def capture(self,name,data):
        folder=os.environ.get("INSIGHTS_QA_RESULT")
        if folder:
            path=Path(folder);path.mkdir(parents=True,exist_ok=True)
            (path/(name+".json")).write_text(json.dumps({"ok":True,"data":data},ensure_ascii=False),encoding="utf-8")

    def test_on_time_receipt_and_video_threshold_readonly(self):
        assignment=self.assignment();received=self.due-timedelta(minutes=1)
        self.submit(assignment,received);self.watch(received-timedelta(seconds=10))
        paths=[self.review,self.learning,self.lineage]
        before=[hashlib.sha256(p.read_bytes()).hexdigest() for p in paths]
        data=self.get()
        self.assertEqual(data["rate"],100.0);self.assertEqual(data["tasks"][0]["status"],"on_time")
        self.assertEqual(before,[hashlib.sha256(p.read_bytes()).hexdigest() for p in paths])
        self.capture("success",data)

    def test_client_checked_at_cannot_make_late_receipt_on_time(self):
        assignment=self.assignment();received=self.due+timedelta(minutes=10)
        self.submit(assignment,received);self.watch(self.due-timedelta(minutes=5))
        data=self.get();self.assertEqual(data["rate"],0.0);self.assertEqual(data["tasks"][0]["status"],"late")

    def test_watch_after_submission_and_rejected_heartbeat_do_not_count(self):
        assignment=self.assignment();received=self.due-timedelta(minutes=1)
        self.submit(assignment,received)
        self.watch(received-timedelta(minutes=1),accepted=0)
        self.watch(received+timedelta(minutes=1))
        data=self.get();self.assertEqual(data["rate"],0.0);self.assertEqual(data["tasks"][0]["status"],"incomplete")

    def test_personal_extension_changes_only_own_deadline(self):
        assignment=self.assignment();received=self.due+timedelta(minutes=10)
        self.submit(assignment,received);self.watch(self.due-timedelta(minutes=5))
        save_override(kind="assignment",target_key=assignment.assignment_id,school_name="示例学校",student_name="测试同学",
                      deadline=self.now+timedelta(days=1),reason="延期",user=self.teacher)
        data=self.get();self.assertEqual(data["rate"],100.0);self.assertEqual(data["tasks"][0]["deadline_source"],"personal")

    def test_missing_lineage_is_pending_not_zero(self):
        self.assignment();self.lineage.write_text('{}')
        data=self.get();self.assertIsNone(data["rate"]);self.assertEqual(data["pending_count"],1)
        self.capture("pending",data)

    def test_empty_and_inactive_identity(self):
        data=self.get();self.assertEqual(data["tasks"],[]);self.assertIsNone(data["rate"])
        self.capture("empty",data)
        self.student.is_active=False;self.student.save()
        response=self.client.get(reverse("api-student-insights"),{"student_id":"测试同学","school_name":"示例学校"})
        self.assertEqual(response.status_code,404)

    def test_server_local_naive_receipt_uses_project_timezone(self):
        assignment=self.assignment();received=self.due-timedelta(minutes=1)
        self.submit(assignment,received);self.watch(received-timedelta(seconds=10))
        local=timezone.localtime(received).strftime("%Y-%m-%d %H:%M:%S")
        with closing(sqlite3.connect(self.review)) as conn,conn:conn.execute("UPDATE submissions SET received_at=?",(local,))
        self.assertEqual(self.get()["rate"],100.0)

    def test_same_name_across_schools_marks_pending(self):
        other=get_user_model().objects.create_user("other-school")
        other.profile.student_name="测试同学";other.profile.school_name="另一个学校";other.profile.save()
        assignment=self.assignment();received=self.due-timedelta(minutes=1)
        self.submit(assignment,received);self.watch(received-timedelta(seconds=10))
        data=self.get();self.assertIsNone(data["rate"]);self.assertEqual(data["tasks"][0]["status"],"pending")


    def test_original_url_alias_matches_real_desktop_video_id(self):
        assignment=self.assignment();received=self.due-timedelta(minutes=1)
        self.submit(assignment,received);self.watch(received-timedelta(seconds=10))
        url="https://www.bilibili.com/video/BVFIXTURE/?p=1"
        data=json.loads(self.lineage.read_text(encoding="utf-8"))
        episode=data["students"][0]["episodes"][0]
        episode["key"]="BVFIXTURE:P1";episode["url"]=url
        self.lineage.write_text(json.dumps(data),encoding="utf-8")
        video_id=hashlib.sha1(url.encode()).hexdigest()[:10]
        with closing(sqlite3.connect(self.learning)) as conn,conn:
            conn.execute("UPDATE learning_heartbeats SET video_key=?",(video_id,))
        self.assertEqual(self.get()["rate"],100.0)

    def test_unmapped_video_key_is_pending_instead_of_failed(self):
        assignment=self.assignment();received=self.due-timedelta(minutes=1)
        self.submit(assignment,received);self.watch(received-timedelta(seconds=10))
        with closing(sqlite3.connect(self.learning)) as conn,conn:
            conn.execute("UPDATE learning_heartbeats SET video_key='unknown-legacy-hash'")
        data=self.get();self.assertIsNone(data["rate"])
        self.assertEqual(data["tasks"][0]["status"],"pending")
