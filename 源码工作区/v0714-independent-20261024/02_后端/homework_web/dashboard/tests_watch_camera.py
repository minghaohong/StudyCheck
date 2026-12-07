# -*- coding: utf-8 -*-
"""摄像头监测教师端（C3）回归测试。

覆盖：
1. 未登录 GET 复核页 → 302 跳登录；学生 GET → 403；教师 GET → 200；
2. 开关默认关；教师 POST 改开关 → 配置落盘 + receiver 审计新增一条；
   非法字段 → 400，且不写配置；
3. 照片查看记审计日志（谁/何时/看了谁的），学生看 → 403；
4. 豁免创建/取消 → 门禁输入 counted_watch_seconds 从 0 变全额；
5. 迁移 0026 已建表（本模块能跑即证明）。

路由用本模块 urlpatterns（完整站点 urlconf + 本路由）作临时 ROOT_URLCONF，
与 tests_sc33_config.py 同一套做法。
"""
from __future__ import annotations

import gc
import json
import os
import sqlite3
import sys
import tempfile
from contextlib import closing
from pathlib import Path
from unittest import mock

from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings
from django.urls import path

from accounts.models import Profile
from dashboard import watch_review
from dashboard.models import WatchEvidenceAuditLog, WatchExemption
from homework_web import urls as _site_urls

urlpatterns = [
    *_site_urls.urlpatterns,
    path("teacher/watch-evidence/", watch_review.watch_evidence_review,
         name="teacher-watch-evidence"),
    path("teacher/watch-evidence/photo/<int:evidence_id>/",
         watch_review.watch_evidence_photo, name="teacher-watch-evidence-photo"),
    path("teacher/api/watch-monitor-settings", watch_review.watch_monitor_settings,
         name="teacher-api-watch-monitor-settings"),
    path("teacher/api/watch-exemptions", watch_review.watch_exemption_create,
         name="teacher-api-watch-exemptions"),
    path("teacher/api/watch-exemptions/revoke", watch_review.watch_exemption_revoke,
         name="teacher-api-watch-exemptions-revoke"),
]

_RECEIVER_DIR = Path(__file__).resolve().parents[2] / "receiver"
STUDENT = "造数据甲"
JPEG = b"\xff\xd8\xff\xe0" + b"\x00" * 200


@override_settings(ROOT_URLCONF=__name__)
class WatchCameraTests(TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        # Windows：sqlite3 连接（with 只提交不关闭，对象成环后只靠循环 GC
        # 才释放）与 test client 响应（response.json 是绑了自身的 partial，
        # 自成循环）都会在清理时仍占着临时目录里的文件；先强制收一轮 GC
        # 再删目录，否则 WinError 32。cleanup 按 LIFO，先注册的后跑。
        self.addCleanup(gc.collect)
        self.data_dir = Path(self.tmp.name)
        # receiver 数据目录指向临时目录：配置 + watch_evidence.db + 照片都在里面。
        self.config_path = self.data_dir / "watch_monitor_config.json"
        patcher = mock.patch.dict(os.environ, {
            watch_review.CONFIG_PATH_ENV: str(self.config_path),
            watch_review.DB_PATH_ENV: str(self.data_dir / "watch_evidence.db"),
            watch_review.EVIDENCE_DIR_ENV: str(self.data_dir / "watch_evidence"),
            watch_review.RECEIVER_DIR_ENV: str(_RECEIVER_DIR),
        })
        patcher.start()
        self.addCleanup(patcher.stop)
        sys.path.insert(0, str(_RECEIVER_DIR))
        import watch_evidence as we
        self.we = we
        # 造一个学习会话 + 一张已存照片（走正式 store_evidence 全程）。
        # closing：with sqlite3.connect 只提交不关闭连接，须显式 close，
        # 否则连接对象成环、Windows 上删临时目录时仍占着 learning_sessions.db。
        with closing(sqlite3.connect(str(self.data_dir / "learning_sessions.db"))) as conn:
            conn.execute(
                "CREATE TABLE IF NOT EXISTS learning_sessions ("
                " session_id TEXT PRIMARY KEY, student_id TEXT NOT NULL,"
                " effective_seconds REAL NOT NULL DEFAULT 0)")
            conn.execute(
                "INSERT INTO learning_sessions (session_id, student_id, effective_seconds)"
                " VALUES (?, ?, ?)", ("sess-1", STUDENT, 1200.0))
            conn.commit()
        we.save_config(self.data_dir, {"enabled": True}, actor="test")
        we.record_consent(we.db_path(self.data_dir), STUDENT, True)
        self.evidence = we.store_evidence(
            data_dir=self.data_dir, student_id=STUDENT, session_id="sess-1",
            video_key="v1", captured_at="2026-12-07T10:00:00+00:00",
            position_seconds=42.0, jpeg_bytes=JPEG, face_present=True)

    def _make_user(self, username: str, *, role: str, staff: bool = False):
        user = get_user_model().objects.create_user(username, password="pw123456", is_staff=staff)
        profile = user.profile
        profile.role = role
        profile.save()
        return user

    def test_review_page_requires_teacher(self):
        url = "/teacher/watch-evidence/"
        self.assertEqual(self.client.get(url).status_code, 302)  # 未登录跳登录
        student = self._make_user("stu1", role=Profile.Role.STUDENT)
        self.client.force_login(student)
        self.assertEqual(self.client.get(url).status_code, 403)
        teacher = self._make_user("tea1", role=Profile.Role.TEACHER)
        self.client.force_login(teacher)
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, STUDENT)
        self.assertContains(response, "弱证据")

    def test_settings_default_off_and_teacher_toggle(self):
        # 默认关：删掉 setUp 里开的开关，重读应为关。
        self.config_path.unlink()
        teacher = self._make_user("tea1", role=Profile.Role.TEACHER)
        self.client.force_login(teacher)
        response = self.client.get("/teacher/api/watch-monitor-settings")
        self.assertEqual(response.status_code, 200)
        self.assertFalse(response.json()["config"]["enabled"])
        # 学生读开关 → 403。
        student = self._make_user("stu1", role=Profile.Role.STUDENT)
        self.client.force_login(student)
        self.assertEqual(self.client.get("/teacher/api/watch-monitor-settings").status_code, 403)
        self.client.force_login(teacher)
        # 非法字段 → 400，且不写配置。
        bad = self.client.post("/teacher/api/watch-monitor-settings",
                               json.dumps({"updates": {"nope": True}}),
                               content_type="application/json")
        self.assertEqual(bad.status_code, 400)
        self.assertFalse(self.config_path.exists())
        # 合法改开关 → 落盘 + receiver 审计新增一条。
        ok = self.client.post("/teacher/api/watch-monitor-settings",
                              json.dumps({"updates": {"enabled": True}, "reason": "试点开启"}),
                              content_type="application/json")
        self.assertEqual(ok.status_code, 200)
        self.assertTrue(ok.json()["config"]["enabled"])
        audit = self.we.last_audit_record(self.data_dir)
        self.assertEqual(audit["actor"], "tea1")
        self.assertEqual(audit["changes"]["enabled"]["to"], True)

    def test_photo_view_writes_audit_log(self):
        teacher = self._make_user("tea1", role=Profile.Role.TEACHER)
        self.client.force_login(teacher)
        response = self.client.get(f"/teacher/watch-evidence/photo/{self.evidence['id']}/")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response["Content-Type"], "image/jpeg")
        logs = WatchEvidenceAuditLog.objects.filter(action="view")
        self.assertEqual(logs.count(), 1)
        self.assertEqual(logs[0].student_id, STUDENT)
        self.assertEqual(logs[0].actor, teacher)
        self.assertEqual(logs[0].evidence_id, self.evidence["id"])
        # 学生看照片 → 403，且不写审计。
        student = self._make_user("stu1", role=Profile.Role.STUDENT)
        self.client.force_login(student)
        self.assertEqual(
            self.client.get(f"/teacher/watch-evidence/photo/{self.evidence['id']}/").status_code, 403)
        self.assertEqual(WatchEvidenceAuditLog.objects.filter(action="view").count(), 1)

    def test_exemption_flips_gate_from_zero_to_full(self):
        # 开关开 + 从未上报监测状态 → 门禁计 0。
        django_db = self.data_dir / "django.sqlite3"
        self._write_exemption_table(django_db, [])
        gate = self.we.counted_watch_seconds(
            data_dir=self.data_dir, session_id="sess-1", student_id=STUDENT,
            django_db=django_db)
        self.assertEqual(gate["counted_seconds"], 0.0)
        teacher = self._make_user("tea1", role=Profile.Role.TEACHER)
        self.client.force_login(teacher)
        response = self.client.post("/teacher/api/watch-exemptions",
                                    json.dumps({"student_id": STUDENT, "reason": "无摄像头"}),
                                    content_type="application/json")
        self.assertEqual(response.status_code, 200)
        self.assertTrue(WatchExemption.objects.filter(student_id=STUDENT, active=True).exists())
        self.assertEqual(WatchEvidenceAuditLog.objects.filter(action="exempt").count(), 1)
        # 门禁输入读 Django 库的 dashboard_watchexemption 表（与 receiver 同表结构）：
        # 把 API 刚建的豁免行镜像进一张同结构临时库，验证 gate 认豁免。
        self._write_exemption_table(django_db, [STUDENT])
        gate = self.we.counted_watch_seconds(
            data_dir=self.data_dir, session_id="sess-1", student_id=STUDENT,
            django_db=django_db)
        self.assertEqual(gate["counted_seconds"], 1200.0)
        self.assertEqual(gate["monitoring_state"], "exempt")
        # 取消豁免 → 恢复计 0。
        revoked = self.client.post("/teacher/api/watch-exemptions/revoke",
                                   json.dumps({"student_id": STUDENT}),
                                   content_type="application/json")
        self.assertEqual(revoked.status_code, 200)
        self._write_exemption_table(django_db, [])
        gate = self.we.counted_watch_seconds(
            data_dir=self.data_dir, session_id="sess-1", student_id=STUDENT,
            django_db=django_db)
        self.assertEqual(gate["counted_seconds"], 0.0)

    def _write_exemption_table(self, django_db, active_students):
        # Django 测试库是共享内存库，receiver 的直连 sqlite 读不到；这里按
        # dashboard_watchexemption 的真实表结构另建一张临时库做门禁输入验证。
        # closing：with 只提交不关闭，显式 close 才能在 Windows 上删掉 django.sqlite3。
        with closing(sqlite3.connect(str(django_db))) as conn:
            conn.execute("DROP TABLE IF EXISTS dashboard_watchexemption")
            conn.execute(
                "CREATE TABLE dashboard_watchexemption ("
                " student_id TEXT NOT NULL, active INTEGER NOT NULL DEFAULT 1)")
            for student in active_students:
                conn.execute(
                    "INSERT INTO dashboard_watchexemption (student_id, active) VALUES (?, 1)",
                    (student,))
            conn.commit()
