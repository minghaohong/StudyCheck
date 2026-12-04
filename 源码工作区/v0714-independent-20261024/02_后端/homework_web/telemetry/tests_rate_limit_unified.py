# -*- coding: utf-8 -*-
"""I11-11 X11 限速统一口径契约测试（只备好，待口径确认后落盘）。

锁定的统一口径（以 release/0.14.0 HEAD 42ee847 的
``02_后端/homework_web/telemetry/views.py`` 实测为准，SC-14 定稿）：
- 限流键：machine_id 优先，其次 student_id，最后客户端 IP。
- 分桶：学习事件（learning_heartbeat / video_start / video_end /
  submit / page_stay / paste）走学习桶，默认 600 条/小时/机；
  旧三类（log / crash / video_error）走旧桶，默认 30 条/小时/机。
- 整批原子拒绝：超限整批 429，一条也不入库。
- 批量上限 50 条，超了 400。
- 幂等：同一 dedup_key 重发只留 1 条，第二份计 deduped 不计 accepted。

廖一涵侧（B8，dev/廖一涵分支，不在本树内）的“单 student_id 每小时
500 条”与上述口径键与阈值都不同，不在本测试覆盖内；客户端侧改动
见统一口径文档 §二（客户端须按 machine_id 优先分桶预节流）。
本测试只锁服务端契约：服务端改动导致口径漂移时立刻变红。

跑法（MING staging）：cd 02_后端/homework_web &&
python manage.py test telemetry.tests_rate_limit_unified
"""

import json
import os
from unittest import mock

from django.test import TestCase, override_settings

from .models import ClientEvent

TOKEN = "i11-test-token-12345678"
URL = "/api/telemetry/events/"

OLD = "log"
LEARNING = "learning_heartbeat"


def _event(event_type, machine="", student="", key=None):
    body = {"event_type": event_type, "machine_id": machine,
            "student_id": student, "payload": {}}
    if key is not None:
        body["dedup_key"] = key
    return body


@override_settings(TELEMETRY_MAX_EVENTS_PER_HOUR=3,
                   LEARNING_MAX_EVENTS_PER_HOUR=5,
                   TELEMETRY_MAX_BATCH_EVENTS=50)
class UnifiedRateLimitTests(TestCase):
    def setUp(self):
        self._env = mock.patch.dict(
            os.environ, {"TELEMETRY_API_TOKEN": TOKEN})
        self._env.start()
        self.addCleanup(self._env.stop)

    def _post(self, events):
        return self.client.post(
            URL, data=json.dumps({"events": events}),
            content_type="application/json",
            HTTP_AUTHORIZATION=f"Bearer {TOKEN}")

    def test_machine_key_beats_student_key(self):
        # 同一台机器 3 条旧事件已满；换学生、同机器再报 1 条仍 429
        # （键是 machine，不是 student）。
        first = self._post([_event(OLD, machine="M1", student="S1", key=f"k{i}")
                            for i in range(3)])
        self.assertEqual(first.status_code, 200)
        over = self._post([_event(OLD, machine="M1", student="S2", key="k9")])
        self.assertEqual(over.status_code, 429)
        self.assertEqual(over.json()["limit"], 3)
        # 同学生、换机器：新桶，放行。
        other_machine = self._post(
            [_event(OLD, machine="M2", student="S1", key="k10")])
        self.assertEqual(other_machine.status_code, 200)

    def test_student_fallback_without_machine(self):
        first = self._post([_event(OLD, student="S9", key=f"s{i}")
                            for i in range(3)])
        self.assertEqual(first.status_code, 200)
        over = self._post([_event(OLD, student="S9", key="s9")])
        self.assertEqual(over.status_code, 429)

    def test_learning_and_old_buckets_are_separate(self):
        # 先报满 5 条学习事件，再报 3 条旧事件仍放行（旧桶没被学习事件占）。
        learning = self._post([_event(LEARNING, machine="M3", key=f"L{i}")
                               for i in range(5)])
        self.assertEqual(learning.status_code, 200)
        old = self._post([_event(OLD, machine="M3", key=f"O{i}")
                          for i in range(3)])
        self.assertEqual(old.status_code, 200)
        # 学习桶已满：第 6 条学习事件 429，且限额报 5。
        over_learning = self._post([_event(LEARNING, machine="M3", key="L9")])
        self.assertEqual(over_learning.status_code, 429)
        self.assertEqual(over_learning.json()["limit"], 5)
        # 旧桶也已满：第 4 条旧事件 429，限额报 3。
        over_old = self._post([_event(OLD, machine="M3", key="O9")])
        self.assertEqual(over_old.status_code, 429)
        self.assertEqual(over_old.json()["limit"], 3)

    def test_atomic_batch_reject_stores_nothing(self):
        self._post([_event(OLD, machine="M4", key="a0"),
                    _event(OLD, machine="M4", key="a1")])
        self.assertEqual(ClientEvent.objects.count(), 2)
        over = self._post([_event(OLD, machine="M4", key="a2"),
                           _event(OLD, machine="M4", key="a3")])
        self.assertEqual(over.status_code, 429)
        self.assertEqual(ClientEvent.objects.count(), 2)

    def test_batch_over_50_is_400(self):
        resp = self._post([_event(OLD, machine="M5", key=f"b{i}")
                           for i in range(51)])
        self.assertEqual(resp.status_code, 400)
        self.assertEqual(ClientEvent.objects.count(), 0)

    def test_same_dedup_key_replay_keeps_one_row(self):
        first = self._post([_event(OLD, machine="M6", key="dup-1")])
        self.assertEqual(first.json(), {"accepted": 1, "deduped": 0, "received": 1})
        second = self._post([_event(OLD, machine="M6", key="dup-1")])
        self.assertEqual(second.status_code, 200)
        self.assertEqual(second.json(), {"accepted": 0, "deduped": 1, "received": 1})
        self.assertEqual(ClientEvent.objects.count(), 1)

    def test_ip_fallback_batch_over_limit_is_429(self):
        resp = self._post([_event(OLD, key=f"ip{i}") for i in range(4)])
        self.assertEqual(resp.status_code, 429)
        self.assertEqual(ClientEvent.objects.count(), 0)
