# -*- coding: utf-8 -*-
"""M5 SC-04b：telemetry 接收侧测试。

覆盖：端点鉴权、批量与幂等、指纹聚合、限流、日志包大小与权限、保留期清理。
"""

import json
import os
from datetime import timedelta
from unittest import mock

from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from accounts.models import Profile
from telemetry.fingerprint import compute_fingerprint, extract_frames
from telemetry.models import ClientEvent, EventFingerprint, LogPackage

TOKEN = "test-telemetry-token-12345678"
EVENTS_URL = reverse("telemetry-events")
UPLOAD_URL = reverse("telemetry-log-package-upload")
CRASH_PAYLOAD = {
    "traceback": (
        "Traceback (most recent call last):\n"
        '  File "D:\\app\\main.py", line 42, in run\n'
        "    1/0\n"
        "ZeroDivisionError: division by zero"
    )
}


def _crash_event(machine="M-1", dedup=None, line=42):
    payload = {
        "traceback": (
            "Traceback (most recent call last):\n"
            f'  File "D:\\app\\main.py", line {line}, in run\n'
            "    1/0\n"
            "ZeroDivisionError: division by zero"
        )
    }
    event = {
        "event_type": "crash",
        "machine_id": machine,
        "student_id": "S-1",
        "app_version": "0.12.1",
        "payload": payload,
    }
    if dedup:
        event["dedup_key"] = dedup
    return event


class TelemetryTestCase(TestCase):
    def setUp(self):
        self.token_env = mock.patch.dict(os.environ, {"TELEMETRY_API_TOKEN": TOKEN})
        self.token_env.start()
        self.addCleanup(self.token_env.stop)

    def _auth(self):
        return {"HTTP_AUTHORIZATION": f"Bearer {TOKEN}"}

    def _post_events(self, events, **kwargs):
        return self.client.post(
            EVENTS_URL,
            data=json.dumps({"events": events}),
            content_type="application/json",
            **self._auth(),
            **kwargs,
        )


class EventsEndpointTests(TelemetryTestCase):
    def test_no_token_returns_401(self):
        response = self.client.post(
            EVENTS_URL, data=json.dumps({"events": [_crash_event()]}), content_type="application/json"
        )
        self.assertEqual(response.status_code, 401)

    def test_wrong_token_returns_401(self):
        response = self.client.post(
            EVENTS_URL,
            data=json.dumps({"events": [_crash_event()]}),
            content_type="application/json",
            HTTP_AUTHORIZATION="Bearer wrong-token-00000000",
        )
        self.assertEqual(response.status_code, 401)

    def test_single_event_accepted(self):
        response = self._post_events([_crash_event(dedup="k-1")])
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {"accepted": 1, "deduped": 0, "received": 1})
        self.assertEqual(ClientEvent.objects.count(), 1)

    def test_batch_up_to_50_accepted_over_50_rejected(self):
        events = [_crash_event(machine=f"M-{i}", dedup=f"batch-{i}") for i in range(50)]
        self.assertEqual(self._post_events(events).status_code, 200)
        events = [_crash_event(machine=f"M-{i}", dedup=f"over-{i}") for i in range(51)]
        response = self._post_events(events)
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.json()["error"], "batch_too_large")

    def test_invalid_event_type_rejected(self):
        event = _crash_event()
        event["event_type"] = "explode"
        response = self._post_events([event])
        self.assertEqual(response.status_code, 400)

    def test_dedup_key_replay_keeps_one_row(self):
        event = _crash_event(dedup="replay-1")
        for _ in range(3):
            response = self._post_events([event])
            self.assertEqual(response.status_code, 200)
        self.assertEqual(ClientEvent.objects.count(), 1)
        self.assertEqual(EventFingerprint.objects.count(), 1)
        self.assertEqual(EventFingerprint.objects.first().count, 1)

    def test_same_crash_10_times_one_fingerprint_count_10(self):
        for i in range(10):
            response = self._post_events([_crash_event(dedup=f"same-{i}")])
            self.assertEqual(response.status_code, 200)
        self.assertEqual(ClientEvent.objects.count(), 10)
        self.assertEqual(EventFingerprint.objects.count(), 1)
        fingerprint = EventFingerprint.objects.first()
        self.assertEqual(fingerprint.count, 10)
        self.assertEqual(fingerprint.event_type, "crash")

    def test_rate_limit_31st_event_per_machine_429(self):
        for i in range(30):
            response = self._post_events([_crash_event(dedup=f"rl-{i}")])
            self.assertEqual(response.status_code, 200)
        response = self._post_events([_crash_event(dedup="rl-30")])
        self.assertEqual(response.status_code, 429)
        self.assertEqual(response.json()["error"], "rate_limited")
        self.assertEqual(ClientEvent.objects.count(), 30)

    def test_other_machine_not_limited_by_first_machine(self):
        for i in range(30):
            self._post_events([_crash_event(machine="M-A", dedup=f"a-{i}")])
        response = self._post_events([_crash_event(machine="M-B", dedup="b-0")])
        self.assertEqual(response.status_code, 200)


class FingerprintTests(TestCase):
    def test_line_numbers_ignored(self):
        fp1 = compute_fingerprint("crash", CRASH_PAYLOAD)
        payload2 = dict(CRASH_PAYLOAD)
        payload2["traceback"] = CRASH_PAYLOAD["traceback"].replace("line 42", "line 999")
        fp2 = compute_fingerprint("crash", payload2)
        self.assertEqual(fp1, fp2)

    def test_different_function_different_fingerprint(self):
        fp1 = compute_fingerprint("crash", CRASH_PAYLOAD)
        payload2 = {"traceback": CRASH_PAYLOAD["traceback"].replace("in run", "in start")}
        self.assertNotEqual(fp1, compute_fingerprint("crash", payload2))

    def test_first_five_frames_only(self):
        frames = [{"file": f"a{i}.py", "function": f"f{i}"} for i in range(7)]
        payload = {"stack": frames}
        self.assertEqual(len(extract_frames(payload)), 5)
        payload2 = {"stack": frames[:5] + [{"file": "other.py", "function": "g"}]}
        self.assertEqual(
            compute_fingerprint("crash", payload), compute_fingerprint("crash", payload2)
        )

    def test_no_stack_falls_back_to_message(self):
        fp1 = compute_fingerprint("log", {"message": "disk full"})
        fp2 = compute_fingerprint("log", {"message": "disk full"})
        fp3 = compute_fingerprint("log", {"message": "network down"})
        self.assertEqual(fp1, fp2)
        self.assertNotEqual(fp1, fp3)


class LogPackageTests(TelemetryTestCase):
    def _make_user(self, username, role):
        user = get_user_model().objects.create_user(username=username, password="pw123456")
        Profile.objects.update_or_create(user=user, defaults={"role": role})
        return user

    def test_upload_without_token_401(self):
        response = self.client.post(
            UPLOAD_URL, {"file": SimpleUploadedFile("log.zip", b"x")}
        )
        self.assertEqual(response.status_code, 401)

    def test_upload_over_5mb_413(self):
        big = SimpleUploadedFile("log.zip", b"x" * (5 * 1024 * 1024 + 1))
        response = self.client.post(UPLOAD_URL, {"file": big}, **self._auth())
        self.assertEqual(response.status_code, 413)
        self.assertEqual(LogPackage.objects.count(), 0)

    @override_settings(TELEMETRY_LOG_PACKAGES_DIR="/tmp/m5_test_log_packages")
    def test_upload_ok_returns_fb_number(self):
        import shutil

        shutil.rmtree("/tmp/m5_test_log_packages", ignore_errors=True)
        small = SimpleUploadedFile("log.zip", b"fake-zip-bytes")
        response = self.client.post(UPLOAD_URL, {"file": small}, **self._auth())
        self.assertEqual(response.status_code, 201)
        body = response.json()
        self.assertRegex(body["package_id"], r"^FB-\d{8}-\d{4}$")
        self.assertEqual(body["size_bytes"], len(b"fake-zip-bytes"))
        self.assertEqual(LogPackage.objects.count(), 1)
        shutil.rmtree("/tmp/m5_test_log_packages", ignore_errors=True)

    @override_settings(TELEMETRY_LOG_PACKAGES_DIR="/tmp/m5_test_log_packages")
    def test_download_teacher_403_admin_200_anonymous_401(self):
        import shutil

        shutil.rmtree("/tmp/m5_test_log_packages", ignore_errors=True)
        small = SimpleUploadedFile("log.zip", b"fake-zip-bytes")
        package_id = self.client.post(UPLOAD_URL, {"file": small}, **self._auth()).json()["package_id"]
        url = reverse("telemetry-log-package-download", args=[package_id])
        self.assertEqual(self.client.get(url).status_code, 401)
        teacher = self._make_user("teacher1", Profile.Role.TEACHER)
        self.client.force_login(teacher)
        self.assertEqual(self.client.get(url).status_code, 403)
        admin = self._make_user("admin1", Profile.Role.ADMIN)
        self.client.force_login(admin)
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(b"".join(response.streaming_content), b"fake-zip-bytes")
        shutil.rmtree("/tmp/m5_test_log_packages", ignore_errors=True)


class PurgeCommandTests(TelemetryTestCase):
    def test_purge_deletes_older_than_90_days_keeps_recent(self):
        self._post_events([_crash_event(dedup="old-1")])
        self._post_events([_crash_event(machine="M-2", dedup="new-1")])
        old_cutoff = timezone.now() - timedelta(days=91)
        ClientEvent.objects.filter(dedup_key="old-1").update(created_at=old_cutoff)
        EventFingerprint.objects.update(last_seen=old_cutoff)
        # 新事件的指纹行也被改旧了：单独把新事件的指纹行改回最近。
        new_fp = ClientEvent.objects.get(dedup_key="new-1").fingerprint
        EventFingerprint.objects.filter(fingerprint=new_fp).update(last_seen=timezone.now())
        from django.core.management import call_command

        call_command("purge_client_errors", "--dry-run")
        self.assertEqual(ClientEvent.objects.count(), 2)
        call_command("purge_client_errors")
        self.assertEqual(ClientEvent.objects.count(), 1)
        self.assertEqual(ClientEvent.objects.first().dedup_key, "new-1")
        self.assertEqual(EventFingerprint.objects.count(), 1)
        self.assertEqual(EventFingerprint.objects.first().fingerprint, new_fp)
