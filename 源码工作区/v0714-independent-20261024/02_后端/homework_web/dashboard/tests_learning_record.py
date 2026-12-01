# -*- coding: utf-8 -*-
"""SC-14 学习记录器服务端测试。

覆盖：
- SC-14-2：固定事件序列喂 MD 生成器，统计值与独立重算一致；去重、空事件、
  心跳 30 秒封顶、正确率"未设置"。
- SC-14-3：教师端周 MD zip 下载：教师/管理员 200、包内 7 个 MD、文件名含
  学生与周起止；未登录 302、学生 403、不存在学生 404、非法 week_start 400。

路由挂载点在 ``dashboard/urls.py``（红级文件，由主控落路由 REQ-SC14-ROUTE）。
测试用本模块 ``urlpatterns``（完整站点 urlconf + 本路由）作临时 ROOT_URLCONF，
视图与正式路由用的是同一个 ``dashboard.learning_record_views.week_pack``。
"""
from __future__ import annotations

import io
import uuid
import zipfile
from datetime import date, datetime, timedelta, timezone

from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings
from django.urls import path

from accounts.models import Profile
from dashboard import learning_record
from dashboard.learning_record_views import week_pack
from homework_web import urls as _site_urls
from telemetry.models import ClientEvent

urlpatterns = [
    *_site_urls.urlpatterns,
    path(
        "teacher/api/learning-records/<str:student_id>/week-pack",
        week_pack,
        name="teacher-api-learning-records-week-pack",
    ),
]

TZ_CN = timezone(timedelta(hours=8))
DAY = date(2026, 11, 30)
WEEK_START = date(2026, 11, 30)


def _ev(event_type, *, at, video_key="", interval=None, merged=1, student_id="stu-001"):
    payload: dict = {}
    if video_key:
        payload["video_key"] = video_key
    if interval is not None:
        payload["interval_seconds"] = interval
    if merged != 1:
        payload["merged_count"] = merged
    return {
        "event_type": event_type,
        "student_id": student_id,
        "payload": payload,
        "client_event_at": at,
        "dedup_key": f"dk-{uuid.uuid4().hex}",
    }


def fixed_sequence():
    """固定事件序列：v1 看完（3 次心跳各 10 秒）、v2 只开始、1 提交、1 粘贴、1 停留。"""
    base = datetime(2026, 11, 30, 9, 0, tzinfo=TZ_CN)
    return [
        _ev("video_start", at=base, video_key="v1"),
        _ev("learning_heartbeat", at=base + timedelta(seconds=10), video_key="v1", interval=10),
        _ev("learning_heartbeat", at=base + timedelta(seconds=20), video_key="v1", interval=10),
        _ev("learning_heartbeat", at=base + timedelta(seconds=30), video_key="v1", interval=10),
        _ev("video_end", at=base + timedelta(seconds=40), video_key="v1"),
        _ev("video_start", at=base + timedelta(hours=1), video_key="v2"),
        _ev("submit", at=base + timedelta(hours=2)),
        _ev("paste", at=base + timedelta(hours=2, minutes=1)),
        _ev("page_stay", at=base + timedelta(hours=3)),
    ]


class DailyStatsPureTests(TestCase):
    def test_md_stats_match_fixed_sequence(self):
        stats, text = learning_record.build_daily_md(
            fixed_sequence(), "stu-001", DAY, target_video_count=4
        )
        # 独立重算：9 条事件；有效时长 3×10=30；完成视频 1/4=25.0%；剩余 3。
        self.assertEqual(stats["event_count"], 9)
        self.assertEqual(stats["effective_seconds"], 30)
        self.assertEqual(stats["distinct_videos"], 2)
        self.assertEqual(stats["completed_videos"], 1)
        self.assertEqual(stats["completion_rate"], 25.0)
        self.assertEqual(stats["remaining_video_count"], 3)
        self.assertEqual(stats["submits"], 1)
        self.assertEqual(stats["pastes"], 1)
        self.assertEqual(stats["risk_flags"], [])
        self.assertEqual(stats["learning_risk"], "高")
        self.assertIsNone(stats["accuracy_rate"])
        self.assertIsNone(stats["on_time_rate"])
        self.assertIn("25.0%", text)
        self.assertIn("正确率 | 未设置", text)
        self.assertIn("学习过程记录2026-11-30", text)

    def test_accuracy_unset_without_target(self):
        stats, text = learning_record.build_daily_md(fixed_sequence(), "stu-001", DAY)
        self.assertIsNone(stats["completion_rate"])
        self.assertIsNone(stats["remaining_video_count"])
        self.assertEqual(stats["learning_risk"], "未设置")
        self.assertIn("完成率 | 未设置", text)

    def test_duplicate_events_deduped(self):
        events = fixed_sequence()
        doubled = events + [dict(events[0])]
        stats, _ = learning_record.build_daily_md(doubled, "stu-001", DAY)
        self.assertEqual(stats["event_count"], 9)

    def test_heartbeat_interval_capped_at_30s(self):
        base = datetime(2026, 11, 30, 9, 0, tzinfo=TZ_CN)
        events = [_ev("learning_heartbeat", at=base, video_key="v1", interval=120)]
        stats, _ = learning_record.build_daily_md(events, "stu-001", DAY)
        self.assertEqual(stats["effective_seconds"], 30)

    def test_merged_heartbeat_counts_merged_intervals(self):
        base = datetime(2026, 11, 30, 9, 0, tzinfo=TZ_CN)
        events = [_ev("learning_heartbeat", at=base, video_key="v1", interval=25, merged=3)]
        stats, _ = learning_record.build_daily_md(events, "stu-001", DAY)
        self.assertEqual(stats["effective_seconds"], 25)

    def test_empty_day_stats_and_md(self):
        stats, text = learning_record.build_daily_md([], "stu-001", DAY)
        self.assertEqual(stats["event_count"], 0)
        self.assertEqual(stats["effective_seconds"], 0)
        self.assertEqual(stats["risk_flags"], ["not_submitted"])
        self.assertIn("当日无学习事件", text)

    def test_non_learning_events_ignored(self):
        base = datetime(2026, 11, 30, 9, 0, tzinfo=TZ_CN)
        events = fixed_sequence() + [_ev("crash", at=base)]
        stats, _ = learning_record.build_daily_md(events, "stu-001", DAY)
        self.assertEqual(stats["event_count"], 9)

    def test_week_pack_always_seven_files(self):
        zip_bytes, names = learning_record.build_week_pack(
            fixed_sequence(), "stu-001", WEEK_START
        )
        self.assertEqual(len(names), 7)
        self.assertEqual(names[0], "学习过程记录2026-11-30.md")
        self.assertEqual(names[6], "学习过程记录2026-12-06.md")
        with zipfile.ZipFile(io.BytesIO(zip_bytes)) as zf:
            self.assertEqual(sorted(zf.namelist()), sorted(names))
            day0 = zf.read(names[0]).decode("utf-8")
            self.assertIn("学习过程记录2026-11-30", day0)
            self.assertIn("事件总数：9", day0)
            day1 = zf.read(names[1]).decode("utf-8")
            self.assertIn("当日无学习事件", day1)


@override_settings(ROOT_URLCONF=__name__)
class WeekPackApiTests(TestCase):
    def setUp(self):
        self.teacher = self._make_user("teacher-sc14", role="teacher", staff=True)
        self.admin = self._make_user("admin-sc14", role="admin", staff=True)
        self.student = self._make_user("student-sc14", role="student", staff=False)
        # 被查学生：用户名即 student_id。
        self._make_user("stu-001", role="student", staff=False)

    def _make_user(self, username, *, role, staff=False):
        user = get_user_model().objects.create_user(
            username, password="ExamplePass2026!", is_staff=staff
        )
        profile = user.profile
        profile.role = role
        profile.save()
        return user

    def _seed_events(self):
        base = datetime(2026, 11, 30, 9, 0, tzinfo=TZ_CN)
        for index, event in enumerate(fixed_sequence()):
            row = ClientEvent.objects.create(
                event_type=event["event_type"],
                student_id="stu-001",
                payload=event["payload"],
                fingerprint=f"fp-sc14-{index}",
                dedup_key=event["dedup_key"],
                client_event_at=event["client_event_at"],
            )
            ClientEvent.objects.filter(pk=row.pk).update(created_at=base + timedelta(minutes=index))

    def _url(self, student_id="stu-001"):
        return f"/teacher/api/learning-records/{student_id}/week-pack?week_start=2026-11-30"

    def test_anonymous_redirects_to_login(self):
        response = self.client.get(self._url())
        self.assertEqual(response.status_code, 302)
        self.assertIn("login", response["Location"])

    def test_student_forbidden(self):
        self.client.force_login(self.student)
        response = self.client.get(self._url())
        self.assertEqual(response.status_code, 403)

    def test_teacher_gets_zip_with_seven_mds(self):
        self._seed_events()
        self.client.force_login(self.teacher)
        response = self.client.get(self._url())
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response["Content-Type"], "application/zip")
        self.assertIn("stu-001", response["Content-Disposition"])
        self.assertIn("2026-11-30_to_2026-12-06", response["Content-Disposition"])
        with zipfile.ZipFile(io.BytesIO(response.content)) as zf:
            names = zf.namelist()
            self.assertEqual(len(names), 7)
            self.assertIn("学习过程记录2026-11-30.md", names)
            day0 = zf.read("学习过程记录2026-11-30.md").decode("utf-8")
            self.assertIn("事件总数：9", day0)
            self.assertIn("正确率 | 未设置", day0)
            day1 = zf.read("学习过程记录2026-12-01.md").decode("utf-8")
            self.assertIn("当日无学习事件", day1)

    def test_admin_gets_200(self):
        self.client.force_login(self.admin)
        response = self.client.get(self._url())
        self.assertEqual(response.status_code, 200)

    def test_unknown_student_404(self):
        self.client.force_login(self.teacher)
        response = self.client.get(self._url("stu-999"))
        self.assertEqual(response.status_code, 404)

    def test_invalid_week_start_400(self):
        self.client.force_login(self.teacher)
        response = self.client.get(
            "/teacher/api/learning-records/stu-001/week-pack?week_start=not-a-date"
        )
        self.assertEqual(response.status_code, 400)

    def test_post_not_allowed(self):
        self.client.force_login(self.teacher)
        response = self.client.post(self._url())
        self.assertEqual(response.status_code, 405)
