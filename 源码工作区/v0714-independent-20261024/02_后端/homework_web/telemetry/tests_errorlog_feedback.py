# -*- coding: utf-8 -*-
"""错误日志反馈（2026-12-06）：错误列表/热榜/详情/转工单/回复内容。

fail-before：在基线 fd67847 上跑本文件——4 个新接口名不存在（reverse 404），
FeedbackTicket 无 reply 字段；全部失败。fail-after：补丁落入 worktree 后全过。
"""

import json
from datetime import timedelta

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from accounts.models import Profile
from telemetry.models import (
    ClientEvent,
    EventFingerprint,
    FeedbackStatus,
    FeedbackStatusLog,
    FeedbackTicket,
)

LIST_URL = "/api/telemetry/errors/"
FINGERPRINTS_URL = "/api/telemetry/fingerprints/"


def _make_user(username, role=None, staff=False):
    user = get_user_model().objects.create_user(username, password="pw-123456")
    if staff:
        user.is_staff = True
        user.save(update_fields=["is_staff"])
    if role is not None:
        # Profile 可能已被建号信号自动创建：get_or_create 后再改角色，
        # 不要直接 create（会撞 OneToOne 唯一约束）。
        profile, _ = Profile.objects.get_or_create(user=user)
        if profile.role != role:
            profile.role = role
            profile.save(update_fields=["role"])
    return user


def _make_event(**overrides):
    data = {
        "event_type": "crash",
        "student_id": "S-1",
        "machine_id": "M-1",
        "assignment_id": "A-1",
        "app_version": "0.14.0",
        "payload": {
            "exception": "ZeroDivisionError",
            "traceback": 'Traceback (most recent call last):\n  File "D:\\app\\main.py", line 42\nZeroDivisionError: division by zero',
        },
        "correlation_id": "corr-1",
        "fingerprint": "fp-crash-1",
    }
    data.update(overrides)
    return ClientEvent.objects.create(**data)


def _make_fingerprint(fingerprint, event_type="crash", count=1, days_ago=0):
    row = EventFingerprint.objects.create(
        fingerprint=fingerprint,
        event_type=event_type,
        count=count,
        sample_payload={"exception": "ZeroDivisionError"},
    )
    if days_ago:
        EventFingerprint.objects.filter(fingerprint=fingerprint).update(
            last_seen=timezone.now() - timedelta(days=days_ago)
        )
        row.refresh_from_db()
    return row


class ErrorLogFeedbackTestCase(TestCase):
    def setUp(self):
        self.teacher = _make_user("teacher1", role=Profile.Role.TEACHER)
        self.admin = _make_user("admin1", staff=True)
        self.student = _make_user("student1", role=Profile.Role.STUDENT)


class ErrorListTests(ErrorLogFeedbackTestCase):
    def test_anonymous_redirected_to_login(self):
        response = self.client.get(LIST_URL)
        self.assertEqual(response.status_code, 302)

    def test_student_forbidden(self):
        self.client.force_login(self.student)
        self.assertEqual(self.client.get(LIST_URL).status_code, 403)

    def test_admin_can_list(self):
        _make_event()
        self.client.force_login(self.admin)
        response = self.client.get(LIST_URL)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["total"], 1)

    def test_default_excludes_learning_events(self):
        _make_event(event_type="crash", correlation_id="c-crash")
        _make_event(
            event_type="learning_heartbeat",
            correlation_id="c-learn",
            fingerprint="fp-learn-1",
            payload={"video_key": "v1"},
        )
        self.client.force_login(self.teacher)
        body = self.client.get(LIST_URL).json()
        self.assertEqual(body["total"], 1)
        self.assertEqual(body["items"][0]["event_type"], "crash")
        body_all = self.client.get(LIST_URL, {"event_type": "all"}).json()
        self.assertEqual(body_all["total"], 2)

    def test_filters(self):
        _make_event(machine_id="M-1", correlation_id="c-1", fingerprint="fp-1")
        _make_event(machine_id="M-2", correlation_id="c-2", fingerprint="fp-2")
        self.client.force_login(self.teacher)
        self.assertEqual(self.client.get(LIST_URL, {"machine_id": "M-2"}).json()["total"], 1)
        self.assertEqual(self.client.get(LIST_URL, {"fingerprint": "fp-1"}).json()["total"], 1)
        self.assertEqual(
            self.client.get(LIST_URL, {"event_type": "video_error"}).json()["total"], 0
        )
        self.assertEqual(
            self.client.get(LIST_URL, {"student_id": "S-1"}).json()["total"], 2
        )

    def test_since_until_filter(self):
        old = _make_event(correlation_id="c-old", fingerprint="fp-old")
        ClientEvent.objects.filter(id=old.id).update(
            created_at=timezone.now() - timedelta(days=10)
        )
        _make_event(correlation_id="c-new", fingerprint="fp-new")
        self.client.force_login(self.teacher)
        since = (timezone.now() - timedelta(days=1)).isoformat()
        self.assertEqual(self.client.get(LIST_URL, {"since": since}).json()["total"], 1)
        until = (timezone.now() - timedelta(days=1)).isoformat()
        self.assertEqual(self.client.get(LIST_URL, {"until": until}).json()["total"], 1)

    def test_invalid_filters_400(self):
        self.client.force_login(self.teacher)
        self.assertEqual(
            self.client.get(LIST_URL, {"event_type": "explode"}).status_code, 400
        )
        self.assertEqual(
            self.client.get(LIST_URL, {"since": "not-a-date"}).status_code, 400
        )
        self.assertEqual(
            self.client.get(LIST_URL, {"until": "not-a-date"}).status_code, 400
        )

    def test_limit_capped_at_100_and_offset(self):
        for i in range(3):
            _make_event(correlation_id=f"c-{i}", fingerprint=f"fp-{i}")
        self.client.force_login(self.teacher)
        body = self.client.get(LIST_URL, {"limit": 500}).json()
        self.assertEqual(body["limit"], 100)
        self.assertEqual(body["total"], 3)
        body = self.client.get(LIST_URL, {"limit": 2, "offset": 2}).json()
        self.assertEqual(len(body["items"]), 1)

    def test_traceback_not_exposed_in_payload(self):
        _make_event()
        self.client.force_login(self.teacher)
        item = self.client.get(LIST_URL).json()["items"][0]
        self.assertEqual(item["payload"], {"exception": "ZeroDivisionError"})
        self.assertNotIn("traceback", item["payload"])


class FingerprintRankingTests(ErrorLogFeedbackTestCase):
    def test_ranking_order_by_count_desc(self):
        _make_fingerprint("fp-hot", count=5)
        _make_fingerprint("fp-cold", count=2)
        self.client.force_login(self.teacher)
        body = self.client.get(FINGERPRINTS_URL).json()
        self.assertEqual([row["fingerprint"] for row in body["items"]], ["fp-hot", "fp-cold"])
        self.assertEqual(body["items"][0]["count"], 5)
        self.assertEqual(body["days"], 7)

    def test_days_filter_excludes_stale(self):
        _make_fingerprint("fp-fresh", count=9)
        _make_fingerprint("fp-stale", count=99, days_ago=10)
        self.client.force_login(self.teacher)
        body = self.client.get(FINGERPRINTS_URL).json()
        self.assertEqual([row["fingerprint"] for row in body["items"]], ["fp-fresh"])
        body = self.client.get(FINGERPRINTS_URL, {"days": 30}).json()
        self.assertEqual(
            [row["fingerprint"] for row in body["items"]], ["fp-stale", "fp-fresh"]
        )

    def test_student_forbidden(self):
        self.client.force_login(self.student)
        self.assertEqual(self.client.get(FINGERPRINTS_URL).status_code, 403)


class ErrorDetailTests(ErrorLogFeedbackTestCase):
    def test_detail_ok_with_aggregate_and_no_tickets(self):
        event = _make_event()
        _make_fingerprint("fp-crash-1", count=3)
        self.client.force_login(self.teacher)
        response = self.client.get(f"/api/telemetry/errors/{event.id}/")
        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertEqual(body["event"]["id"], event.id)
        self.assertEqual(body["aggregate"]["count"], 3)
        self.assertEqual(body["tickets"], [])

    def test_detail_404(self):
        self.client.force_login(self.teacher)
        self.assertEqual(self.client.get("/api/telemetry/errors/999999/").status_code, 404)

    def test_detail_includes_related_tickets(self):
        event = _make_event()
        FeedbackTicket.objects.create(
            student_id="S-1",
            category="other",
            content="播放闪退",
            correlation_id="corr-1",
            status=FeedbackStatus.PENDING,
        )
        self.client.force_login(self.teacher)
        body = self.client.get(f"/api/telemetry/errors/{event.id}/").json()
        self.assertEqual(len(body["tickets"]), 1)
        self.assertEqual(body["tickets"][0]["category"], "other")


class CreateTicketFromEventTests(ErrorLogFeedbackTestCase):
    def _post(self, event_id, data=None):
        return self.client.post(
            f"/api/telemetry/errors/{event_id}/ticket/",
            data=json.dumps(data or {"category": "video_playback"}),
            content_type="application/json",
        )

    def test_create_201_with_event_linkage(self):
        event = _make_event()
        self.client.force_login(self.teacher)
        response = self._post(event.id)
        self.assertEqual(response.status_code, 201)
        body = response.json()
        self.assertFalse(body["existing"])
        self.assertEqual(body["correlation_id"], "corr-1")
        ticket = FeedbackTicket.objects.get(id=body["ticket_id"])
        self.assertEqual(ticket.status, FeedbackStatus.PENDING)
        self.assertEqual(ticket.student_id, "S-1")
        self.assertEqual(ticket.context["event_id"], event.id)
        self.assertEqual(ticket.context["fingerprint"], "fp-crash-1")
        self.assertIn("crash", ticket.content)
        self.assertTrue(
            FeedbackStatusLog.objects.filter(ticket=ticket, to_status="pending").exists()
        )

    def test_create_twice_returns_existing_200_no_duplicate(self):
        event = _make_event()
        self.client.force_login(self.teacher)
        first = self._post(event.id)
        self.assertEqual(first.status_code, 201)
        second = self._post(event.id)
        self.assertEqual(second.status_code, 200)
        self.assertTrue(second.json()["existing"])
        self.assertEqual(second.json()["ticket_id"], first.json()["ticket_id"])
        self.assertEqual(FeedbackTicket.objects.count(), 1)

    def test_create_with_explicit_content(self):
        event = _make_event()
        self.client.force_login(self.admin)
        response = self._post(event.id, {"category": "download", "content": "下载失败请看"})
        self.assertEqual(response.status_code, 201)
        ticket = FeedbackTicket.objects.get(id=response.json()["ticket_id"])
        self.assertEqual(ticket.content, "下载失败请看")
        self.assertEqual(ticket.category, "download")

    def test_create_invalid_category_400(self):
        event = _make_event()
        self.client.force_login(self.teacher)
        self.assertEqual(self._post(event.id, {"category": "nope"}).status_code, 400)

    def test_create_unknown_event_404(self):
        self.client.force_login(self.teacher)
        self.assertEqual(self._post(999999).status_code, 404)

    def test_create_student_forbidden(self):
        event = _make_event()
        self.client.force_login(self.student)
        self.assertEqual(self._post(event.id).status_code, 403)


class TicketReplyTests(ErrorLogFeedbackTestCase):
    def test_transition_with_reply_stores_it(self):
        ticket = FeedbackTicket.objects.create(
            student_id="S-1",
            category="video_playback",
            content="播放闪退",
            correlation_id="corr-9",
            # 状态机只许前进：replied 只能从 fixed 来（pending→accepted→fixed→replied）。
            status=FeedbackStatus.FIXED,
        )
        self.client.force_login(self.teacher)
        url = reverse("feedback-transition", args=[ticket.id])
        response = self.client.post(url, {"to_status": "replied", "reply": "已定位，下版修复"})
        self.assertEqual(response.status_code, 200)
        ticket.refresh_from_db()
        self.assertEqual(ticket.status, FeedbackStatus.REPLIED)
        self.assertEqual(ticket.reply, "已定位，下版修复")

    def test_my_feedback_returns_reply(self):
        FeedbackTicket.objects.create(
            student_id="S-1",
            category="video_playback",
            content="播放闪退",
            correlation_id="corr-9",
            status=FeedbackStatus.REPLIED,
            reply="已定位，下版修复",
        )
        response = self.client.get(reverse("feedback-mine"), {"student_id": "S-1"})
        self.assertEqual(response.status_code, 200)
        items = response.json()["items"]
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]["reply"], "已定位，下版修复")
