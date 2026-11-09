import json
from datetime import date, timedelta

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.utils import timezone

from accounts.models import Profile
from .models import DailyReport, MessageGroup, ReportDelivery, WeChatExecutor
from .wechat_delivery import enqueue_report, token_hash


class WeChatDeliveryTests(TestCase):
    RAW_TOKEN = "scwx_test_secret"

    def setUp(self):
        self.user = get_user_model().objects.create_user("teacher", password="test")
        Profile.objects.update_or_create(user=self.user, defaults={"role": Profile.Role.TEACHER, "school_name": "测试学校"})
        self.group = MessageGroup.objects.create(
            name="系统测试群",
            channel_id="test-channel",
            created_by=self.user,
        )
        self.report = DailyReport.objects.create(
            group=self.group,
            report_date=date(2026, 11, 1),
            cutoff_at=timezone.now(),
            rules_version="daily-v1",
            snapshot={},
        )
        self.executor = WeChatExecutor.objects.create(
            name="test-pc",
            token_hash=token_hash(self.RAW_TOKEN),
            allowed_channel_ids=["test-channel"],
        )
        self.delivery = ReportDelivery.objects.create(
            report=self.report,
            channel_id="test-channel",
            content="【系统测试】通报",
            idempotency_key="report-1-revision-1",
        )

    def _headers(self):
        return {"HTTP_AUTHORIZATION": f"Bearer {self.RAW_TOKEN}"}

    def test_claim_requires_token_and_returns_only_allowed_task(self):
        self.assertEqual(self.client.post("/api/wechat-executor/claim", data="{}", content_type="application/json").status_code, 401)
        response = self.client.post("/api/wechat-executor/claim", data="{}", content_type="application/json", **self._headers())
        self.assertEqual(response.status_code, 200)
        task = response.json()["task"]
        self.assertEqual(task["id"], self.delivery.pk)
        self.assertEqual(task["channel_id"], "test-channel")
        self.delivery.refresh_from_db()
        self.assertEqual(self.delivery.status, ReportDelivery.Status.RUNNING)
        self.assertEqual(self.delivery.attempts, 1)

    def test_success_result_is_recorded_once(self):
        self.client.post("/api/wechat-executor/claim", data="{}", content_type="application/json", **self._headers())
        url = f"/api/wechat-executor/tasks/{self.delivery.pk}/complete"
        response = self.client.post(
            url,
            data=json.dumps({"outcome": "succeeded", "evidence": {"code": "OK"}}),
            content_type="application/json",
            **self._headers(),
        )
        self.assertEqual(response.status_code, 200)
        self.delivery.refresh_from_db()
        self.assertEqual(self.delivery.status, ReportDelivery.Status.SUCCEEDED)
        self.assertIsNotNone(self.delivery.sent_at)
        self.assertEqual(self.client.post(url, data=json.dumps({"outcome": "succeeded"}), content_type="application/json", **self._headers()).status_code, 409)

    def test_expired_running_task_moves_to_manual_review_not_requeued(self):
        self.delivery.status = ReportDelivery.Status.RUNNING
        self.delivery.executor = self.executor
        self.delivery.lease_until = timezone.now() - timedelta(seconds=1)
        self.delivery.save()
        response = self.client.post("/api/wechat-executor/claim", data="{}", content_type="application/json", **self._headers())
        self.assertIsNone(response.json()["task"])
        self.delivery.refresh_from_db()
        self.assertEqual(self.delivery.status, ReportDelivery.Status.NEEDS_REVIEW)

    def test_executor_cannot_claim_unassigned_channel(self):
        self.delivery.channel_id = "other-channel"
        self.delivery.save(update_fields=("channel_id",))
        response = self.client.post("/api/wechat-executor/claim", data="{}", content_type="application/json", **self._headers())
        self.assertIsNone(response.json()["task"])
        self.delivery.refresh_from_db()
        self.assertEqual(self.delivery.status, ReportDelivery.Status.PENDING)

    def test_same_report_revision_is_enqueued_once(self):
        self.delivery.delete()
        first, first_created = enqueue_report(self.report, "第一份内容")
        second, second_created = enqueue_report(self.report, "不会覆盖已入队快照")
        self.assertTrue(first_created)
        self.assertFalse(second_created)
        self.assertEqual(first.pk, second.pk)
        self.assertEqual(second.content, "第一份内容")

    def test_teacher_can_create_disabled_message_group_configuration(self):
        self.client.force_login(self.user)
        response = self.client.post("/teacher/wechat-delivery/", {
            "name": "系统测试群",
            "channel_id": "second-test-channel",
            "report_hour": "19",
            "report_minute": "0",
        })
        self.assertEqual(response.status_code, 302)
        configured = MessageGroup.objects.get(channel_id="second-test-channel")
        self.assertFalse(configured.is_active)
        self.assertEqual(configured.created_by, self.user)
        self.assertEqual(configured.changes.count(), 1)
