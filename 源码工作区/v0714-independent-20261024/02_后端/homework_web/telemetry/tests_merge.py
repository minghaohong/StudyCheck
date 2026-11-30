# -*- coding: utf-8 -*-
"""R2 T-A1A2 telemetry 合一验收测试（洪底座 + 廖增量）。

至少 8 例：
1. 同异常 10 次 → 1 指纹 count=10（fingerprint 不得当幂等键）
2. 同 dedup_key 重发 → deduped=1
3. 非法 category → 400（不 fallback 到 other）
4. 工单按 correlation_id 可查（事件与工单串联）
5. student_id 空可报
6. 批量 51 → 400（整批原子校验）
7. 无令牌 → 401；未配置令牌 → 503
8. 反馈状态流转全链（pending→accepted→fixed→replied→closed，closed 终态）
9. my_feedback 按 student_id 过滤；缺参 400
"""

import json
import os
from unittest import mock

# 自举：本文件同时兼容两种运行方式，无需 pytest-django，也不依赖仓库外的临时 settings。
#   1) python manage.py test telemetry.tests_merge  （Django 官方 runner，apps 已就绪）
#   2) python -m pytest telemetry/tests_merge.py -q （apps 未就绪时在此自举并建立内存库）
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "homework_web.settings")
os.environ.setdefault("DJANGO_DEBUG", "true")

from django.apps import apps as _django_apps  # noqa: E402

if not _django_apps.ready:
    import django as _django

    _django.setup()
    from django.conf import settings as _settings
    from django.core.management import call_command as _call_command
    from django.test.utils import setup_test_environment as _setup_test_environment

    # 主控合并后补 makemigrations telemetry 前，按模型直建表，避免缺表/缺列。
    _settings.DATABASES["default"]["NAME"] = ":memory:"
    _settings.MIGRATION_MODULES = {"telemetry": None}
    _call_command("migrate", verbosity=0, run_syncdb=True)
    _setup_test_environment()

from django.test import TestCase  # noqa: E402
from django.urls import reverse  # noqa: E402

from telemetry.feedback_views import transition_status
from telemetry.models import (
    ClientEvent,
    EventFingerprint,
    FeedbackStatus,
    FeedbackStatusLog,
    FeedbackTicket,
)

TOKEN = "merge-test-telemetry-token-1234"


def _crash_event(dedup=None, correlation=None, machine="M-MERGE"):
    event = {
        "event_type": "crash",
        "machine_id": machine,
        "student_id": "S-MERGE",
        "app_version": "0.13.0",
        "payload": {
            "traceback": (
                "Traceback (most recent call last):\n"
                '  File "D:\\app\\main.py", line 42, in run\n'
                "    1/0\n"
                "ZeroDivisionError: division by zero"
            )
        },
    }
    if dedup:
        event["dedup_key"] = dedup
    if correlation:
        event["correlation_id"] = correlation
    return event


class MergeTestCase(TestCase):
    def setUp(self):
        env = mock.patch.dict(os.environ, {"TELEMETRY_API_TOKEN": TOKEN})
        env.start()
        self.addCleanup(env.stop)
        self.events_url = reverse("telemetry-events")
        self.feedback_url = reverse("feedback-create")
        self.mine_url = reverse("feedback-mine")

    def _auth(self):
        return {"HTTP_AUTHORIZATION": f"Bearer {TOKEN}"}

    def _post_events(self, events, **kwargs):
        return self.client.post(
            self.events_url,
            data=json.dumps({"events": events}),
            content_type="application/json",
            **self._auth(),
            **kwargs,
        )

    def _post_feedback(self, **overrides):
        data = {
            "student_id": "S-1",
            "category": "video_playback",
            "content": "播放卡顿",
            "context": {"p": 3, "bvid": "BV1xx411c7mD"},
            "correlation_id": "corr-merge-001",
        }
        data.update(overrides)
        return self.client.post(
            self.feedback_url, data=json.dumps(data), content_type="application/json"
        )

    def _new_ticket(self, category="video_playback", student_id="S-1", correlation_id="corr-x"):
        return FeedbackTicket.objects.create(
            student_id=student_id, category=category, correlation_id=correlation_id
        )


class EventsMergeTests(MergeTestCase):
    def test_01_same_anomaly_10_times_one_fingerprint_count_10(self):
        for i in range(10):
            response = self._post_events([_crash_event(dedup=f"same-{i}")])
            self.assertEqual(response.status_code, 200)
        self.assertEqual(ClientEvent.objects.count(), 10)
        self.assertEqual(EventFingerprint.objects.count(), 1)
        fingerprint = EventFingerprint.objects.first()
        self.assertEqual(fingerprint.count, 10)
        self.assertEqual(fingerprint.event_type, "crash")

    def test_02_same_dedup_key_replay_deduped_1(self):
        event = _crash_event(dedup="replay-merge")
        first = self._post_events([event])
        second = self._post_events([event])
        self.assertEqual(first.json(), {"accepted": 1, "deduped": 0, "received": 1})
        self.assertEqual(second.json(), {"accepted": 0, "deduped": 1, "received": 1})
        self.assertEqual(ClientEvent.objects.count(), 1)
        self.assertEqual(EventFingerprint.objects.first().count, 1)

    def test_06_batch_51_returns_400_atomic(self):
        events = [_crash_event(dedup=f"big-{i}", machine=f"M-{i}") for i in range(51)]
        response = self._post_events(events)
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.json()["error"], "batch_too_large")
        self.assertEqual(ClientEvent.objects.count(), 0)

    def test_07_no_token_401_unconfigured_503(self):
        # 配置令牌但请求不带 → 401
        response = self.client.post(
            self.events_url,
            data=json.dumps({"events": [_crash_event()]}),
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 401)
        self.assertEqual(response.json()["error"], "unauthorized")
        # 服务端未配置令牌 → 503
        with mock.patch.dict(os.environ, {"TELEMETRY_API_TOKEN": ""}):
            response = self.client.post(
                self.events_url,
                data=json.dumps({"events": [_crash_event()]}),
                content_type="application/json",
                **self._auth(),
            )
            self.assertEqual(response.status_code, 503)
            self.assertEqual(response.json()["error"], "telemetry_not_configured")

    def test_09_correlation_id_parsed_into_event(self):
        cid = "corr-event-001"
        response = self._post_events([_crash_event(dedup="cid-1", correlation=cid)])
        self.assertEqual(response.status_code, 200)
        self.assertEqual(ClientEvent.objects.get(dedup_key="cid-1").correlation_id, cid)


class FeedbackMergeTests(MergeTestCase):
    def test_03_invalid_category_returns_400_no_fallback(self):
        response = self._post_feedback(category="explode")
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.json()["error"], "invalid_category")
        self.assertEqual(FeedbackTicket.objects.count(), 0)
        # 缺 category 同样按非法处理，不静默落 other
        response = self._post_feedback(category=None)
        self.assertEqual(response.status_code, 400)
        self.assertEqual(FeedbackTicket.objects.count(), 0)

    def test_04_ticket_queryable_by_correlation_id(self):
        cid = "corr-merge-004"
        response = self._post_feedback(correlation_id=cid)
        self.assertEqual(response.status_code, 201)
        self.assertEqual(FeedbackTicket.objects.filter(correlation_id=cid).count(), 1)
        # 同 correlation_id 的事件与工单可串联
        self._post_events([_crash_event(dedup="corr-link", correlation=cid)])
        self.assertEqual(ClientEvent.objects.filter(correlation_id=cid).count(), 1)
        self.assertEqual(FeedbackTicket.objects.filter(correlation_id=cid).count(), 1)

    def test_05_empty_student_id_can_submit_feedback(self):
        response = self._post_feedback(student_id="")
        self.assertEqual(response.status_code, 201)
        ticket = FeedbackTicket.objects.get(id=response.json()["ticket_id"])
        self.assertEqual(ticket.student_id, "")
        self.assertEqual(ticket.status, FeedbackStatus.PENDING)
        # 初始 pending 也留痕
        self.assertEqual(FeedbackStatusLog.objects.filter(ticket=ticket).count(), 1)

    def test_08_feedback_status_full_transition_chain(self):
        response = self._post_feedback()
        ticket = FeedbackTicket.objects.get(id=response.json()["ticket_id"])
        self.assertEqual(ticket.status, FeedbackStatus.PENDING)
        for nxt in ("accepted", "fixed", "replied", "closed"):
            ok, err = transition_status(ticket, nxt, operator="teacher1")
            self.assertTrue(ok, err)
            self.assertEqual(ticket.status, nxt)
        ticket.refresh_from_db()
        self.assertEqual(ticket.status, FeedbackStatus.CLOSED)
        # 1 条创建留痕 + 4 条流转留痕
        self.assertEqual(FeedbackStatusLog.objects.filter(ticket=ticket).count(), 5)
        self.assertEqual(
            list(
                FeedbackStatusLog.objects.filter(ticket=ticket)
                .exclude(from_status="")
                .order_by("changed_at")
                .values_list("to_status", flat=True)
            ),
            ["accepted", "fixed", "replied", "closed"],
        )
        # closed 为终态
        ok, err = transition_status(ticket, "accepted", operator="teacher1")
        self.assertFalse(ok)
        self.assertEqual(err, "invalid_transition")
        # 非法状态值直接拒绝
        ok, err = transition_status(ticket, "explode", operator="teacher1")
        self.assertFalse(ok)
        self.assertEqual(err, "invalid_status")

    def test_08b_side_branch_pending_to_closed_allowed(self):
        ticket = self._new_ticket()
        ok, err = transition_status(ticket, "closed", operator="teacher2")
        self.assertTrue(ok, err)
        ticket.refresh_from_db()
        self.assertEqual(ticket.status, FeedbackStatus.CLOSED)

    def test_09_my_feedback_filters_by_student_id(self):
        self._post_feedback(student_id="S-A", correlation_id="c-a")
        self._post_feedback(student_id="S-B", correlation_id="c-b")
        response = self.client.get(self.mine_url, {"student_id": "S-A"})
        self.assertEqual(response.status_code, 200)
        items = response.json()["items"]
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]["correlation_id"], "c-a")
        self.assertEqual(self.client.get(self.mine_url).status_code, 400)
