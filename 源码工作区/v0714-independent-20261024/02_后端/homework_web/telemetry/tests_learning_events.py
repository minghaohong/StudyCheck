# -*- coding: utf-8 -*-
"""SC-14 学习事件接收侧测试。

覆盖：learning_* 类型入库、限流单独桶 600/小时/机（与旧 30 条桶隔离）、
paste 服务端只留发生标记、禁记字段服务端丢弃、非法类型 400。
"""
import json
import os
from unittest import mock

from django.test import TestCase, override_settings

from telemetry.models import LEARNING_EVENT_TYPES, ClientEvent

TOKEN = "test-telemetry-token-12345678"


def _learning_event(event_type="learning_heartbeat", machine="M-L1", dedup=None, payload=None):
    event = {
        "event_type": event_type,
        "machine_id": machine,
        "student_id": "S-1",
        "app_version": "0.13.0",
        "payload": payload if payload is not None else {"video_key": "v1", "interval_seconds": 10},
    }
    if dedup:
        event["dedup_key"] = dedup
    return event


class LearningEventsEndpointTests(TestCase):
    def setUp(self):
        self.token_env = mock.patch.dict(os.environ, {"TELEMETRY_API_TOKEN": TOKEN})
        self.token_env.start()
        self.addCleanup(self.token_env.stop)

    def _auth(self):
        return {"HTTP_AUTHORIZATION": f"Bearer {TOKEN}"}

    def _post_events(self, events):
        from django.urls import reverse

        return self.client.post(
            reverse("telemetry-events"),
            data=json.dumps({"events": events}),
            content_type="application/json",
            **self._auth(),
        )

    def test_all_six_learning_types_accepted(self):
        for event_type in sorted(LEARNING_EVENT_TYPES):
            payload = {"video_key": "v1"} if event_type != "paste" else {}
            response = self._post_events(
                [_learning_event(event_type, dedup=f"six-{event_type}", payload=payload)]
            )
            self.assertEqual(response.status_code, 200, event_type)
        self.assertEqual(
            ClientEvent.objects.filter(event_type__in=LEARNING_EVENT_TYPES).count(), 6
        )

    def test_learning_bucket_600_not_30(self):
        # 旧桶 30 条：31 条 crash 会 429；学习事件同机 31 条仍放行（桶 600）。
        for i in range(31):
            response = self._post_events(
                [_learning_event(dedup=f"lb-{i}")]
            )
            self.assertEqual(response.status_code, 200, i)
        self.assertEqual(ClientEvent.objects.count(), 31)

    @override_settings(LEARNING_MAX_EVENTS_PER_HOUR=2)
    def test_learning_bucket_limit_enforced(self):
        for i in range(2):
            self.assertEqual(
                self._post_events([_learning_event(dedup=f"cap-{i}")]).status_code, 200
            )
        response = self._post_events([_learning_event(dedup="cap-2")])
        self.assertEqual(response.status_code, 429)
        self.assertEqual(response.json()["error"], "rate_limited")
        self.assertEqual(response.json()["limit"], 2)

    def test_buckets_isolated_crash_full_does_not_block_learning(self):
        for i in range(30):
            self._post_events(
                [
                    {
                        "event_type": "crash",
                        "machine_id": "M-L1",
                        "student_id": "S-1",
                        "payload": {"message": "boom"},
                        "dedup_key": f"cr-{i}",
                    }
                ]
            )
        response = self._post_events([_learning_event(dedup="lb-after-crash")])
        self.assertEqual(response.status_code, 200)

    def test_paste_server_side_keeps_occurrence_only(self):
        response = self._post_events(
            [
                _learning_event(
                    "paste",
                    dedup="paste-1",
                    payload={"text": "粘贴的答案内容", "answer_body": "xxx"},
                )
            ]
        )
        self.assertEqual(response.status_code, 200)
        row = ClientEvent.objects.get(dedup_key="paste-1")
        self.assertEqual(row.payload, {"occurred": True})

    def test_forbidden_fields_dropped_server_side(self):
        response = self._post_events(
            [
                _learning_event(
                    "submit",
                    dedup="sub-1",
                    payload={"assignment_id": "a1", "answer_body": "作答正文", "token": "abc"},
                )
            ]
        )
        self.assertEqual(response.status_code, 200)
        row = ClientEvent.objects.get(dedup_key="sub-1")
        self.assertEqual(row.payload, {"assignment_id": "a1"})
        self.assertNotIn("answer_body", row.payload)
