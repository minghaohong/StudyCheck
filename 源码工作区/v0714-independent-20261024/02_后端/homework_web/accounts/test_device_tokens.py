# -*- coding: utf-8 -*-
"""M6(SC-05): 设备令牌 Django 侧测试。

覆盖任务书 M6 验收在 Django 侧的部分：
- 账号密码 / 一次性激活码都能领令牌，原文只返回一次、库里只存摘要；
- 激活码一次用完、过期失效；同一设备重领会撤销旧令牌；
- 核验接口：无内部密钥 503、密钥错 403、撤销后 401；
- 撤销后令牌失效；统计页只对 staff 开放。
接收端归属改写（A 的令牌写 B 的姓名仍归 A）见接收端测试
02_后端/receiver/test_device_auth.py，那里用真接收端进程验。
"""
from __future__ import annotations

import json
from unittest import mock

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from .models import ActivationCode, DeviceToken, Profile


def _make_student(username, student_name, school="示例学校"):
    user = get_user_model().objects.create_user(username, password="ExamplePass2026!")
    user.profile.school_name = school
    user.profile.student_name = student_name
    user.profile.save()
    return user


class IssueDeviceTokenTests(TestCase):
    def setUp(self):
        cache.clear()
        self.user_a = _make_student("student_a", "张三")
        self.user_b = _make_student("student_b", "李四")
        self.issue_url = reverse("device-token-issue")

    def _issue(self, payload):
        return self.client.post(
            self.issue_url, json.dumps(payload), content_type="application/json"
        )

    def test_issue_with_password_returns_token_once_and_stores_only_hash(self):
        response = self._issue(
            {"username": "student_a", "password": "ExamplePass2026!", "device_id": "dev-001"}
        )
        self.assertEqual(response.status_code, 200)
        data = response.json()
        raw = data["token"]
        self.assertTrue(raw)
        token = DeviceToken.objects.get(user=self.user_a, device_id="dev-001")
        self.assertEqual(token.token_hash, DeviceToken.hash_token(raw))
        self.assertNotEqual(token.token_hash, raw)
        self.assertTrue(token.is_active)
        self.assertEqual(token.auth_mode, DeviceToken.AuthMode.PASSWORD)

    def test_issue_with_wrong_password_is_401(self):
        response = self._issue(
            {"username": "student_a", "password": "WrongPass2026!", "device_id": "dev-001"}
        )
        self.assertEqual(response.status_code, 401)
        self.assertEqual(response.json()["error"], "invalid_credentials")
        self.assertFalse(DeviceToken.objects.filter(user=self.user_a).exists())

    def test_issue_with_activation_code_then_reuse_is_401(self):
        _, code = ActivationCode.create_code(user=self.user_a)
        first = self._issue(
            {"username": "student_a", "activation_code": code, "device_id": "dev-002"}
        )
        self.assertEqual(first.status_code, 200)
        self.assertEqual(first.json()["auth_mode"], "activation_code")
        second = self._issue(
            {"username": "student_a", "activation_code": code, "device_id": "dev-003"}
        )
        self.assertEqual(second.status_code, 401)
        self.assertFalse(DeviceToken.objects.filter(device_id="dev-003").exists())

    def test_issue_with_expired_code_is_401(self):
        instance, code = ActivationCode.create_code(user=self.user_a, ttl_hours=0)
        instance.expires_at = timezone.now() - timezone.timedelta(seconds=1)
        instance.save(update_fields=("expires_at",))
        response = self._issue(
            {"username": "student_a", "activation_code": code, "device_id": "dev-002"}
        )
        self.assertEqual(response.status_code, 401)

    def test_issue_with_other_users_code_is_401(self):
        _, code = ActivationCode.create_code(user=self.user_a)
        response = self._issue(
            {"username": "student_b", "activation_code": code, "device_id": "dev-002"}
        )
        self.assertEqual(response.status_code, 401)

    def test_reissue_same_device_revokes_old_token(self):
        first = self._issue(
            {"username": "student_a", "password": "ExamplePass2026!", "device_id": "dev-001"}
        )
        old_raw = first.json()["token"]
        second = self._issue(
            {"username": "student_a", "password": "ExamplePass2026!", "device_id": "dev-001"}
        )
        self.assertEqual(second.status_code, 200)
        self.assertNotEqual(second.json()["token"], old_raw)
        old = DeviceToken.objects.get(token_hash=DeviceToken.hash_token(old_raw))
        self.assertFalse(old.is_active)
        self.assertEqual(
            DeviceToken.objects.filter(
                user=self.user_a, device_id="dev-001", revoked_at__isnull=True
            ).count(),
            1,
        )

    def test_issue_requires_device_id(self):
        response = self._issue({"username": "student_a", "password": "ExamplePass2026!"})
        self.assertEqual(response.status_code, 400)


class VerifyDeviceTokenTests(TestCase):
    def setUp(self):
        cache.clear()
        self.user_a = _make_student("student_a", "张三")
        self.verify_url = reverse("device-token-verify")
        _, self.raw = DeviceToken.issue(
            user=self.user_a, device_id="dev-001", auth_mode=DeviceToken.AuthMode.PASSWORD
        )

    def _verify(self, raw, secret="internal-secret"):
        return self.client.post(
            self.verify_url,
            json.dumps({"token": raw}),
            content_type="application/json",
            HTTP_X_INTERNAL_SECRET=secret,
        )

    def test_verify_without_secret_configured_is_503(self):
        with mock.patch.dict("os.environ", {"DEVICE_TOKEN_VERIFY_SECRET": ""}):
            response = self._verify(self.raw)
        self.assertEqual(response.status_code, 503)

    def test_verify_with_wrong_secret_is_403(self):
        with mock.patch.dict("os.environ", {"DEVICE_TOKEN_VERIFY_SECRET": "internal-secret"}):
            response = self._verify(self.raw, secret="wrong")
        self.assertEqual(response.status_code, 403)

    def test_verify_returns_identity(self):
        with mock.patch.dict("os.environ", {"DEVICE_TOKEN_VERIFY_SECRET": "internal-secret"}):
            response = self._verify(self.raw)
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertEqual(data["username"], "student_a")
        self.assertEqual(data["student_name"], "张三")
        self.assertEqual(data["school_name"], "示例学校")
        self.assertEqual(data["device_id"], "dev-001")

    def test_verify_revoked_token_is_401(self):
        token = DeviceToken.objects.get(token_hash=DeviceToken.hash_token(self.raw))
        token.revoke()
        with mock.patch.dict("os.environ", {"DEVICE_TOKEN_VERIFY_SECRET": "internal-secret"}):
            response = self._verify(self.raw)
        self.assertEqual(response.status_code, 401)

    def test_verify_unknown_token_is_401(self):
        with mock.patch.dict("os.environ", {"DEVICE_TOKEN_VERIFY_SECRET": "internal-secret"}):
            response = self._verify("not-a-real-token")
        self.assertEqual(response.status_code, 401)


class RevokeAndListTests(TestCase):
    def setUp(self):
        cache.clear()
        self.user_a = _make_student("student_a", "张三")
        self.user_b = _make_student("student_b", "李四")
        _, self.raw = DeviceToken.issue(
            user=self.user_a, device_id="dev-001", auth_mode=DeviceToken.AuthMode.PASSWORD
        )
        self.token = DeviceToken.objects.get(
            token_hash=DeviceToken.hash_token(self.raw)
        )

    def test_owner_can_revoke_and_token_stops_verifying(self):
        self.client.force_login(self.user_a)
        response = self.client.post(
            reverse("device-token-revoke", args=[self.token.pk])
        )
        self.assertEqual(response.status_code, 200)
        self.token.refresh_from_db()
        self.assertFalse(self.token.is_active)
        with mock.patch.dict("os.environ", {"DEVICE_TOKEN_VERIFY_SECRET": "internal-secret"}):
            verify = self.client.post(
                reverse("device-token-verify"),
                json.dumps({"token": self.raw}),
                content_type="application/json",
                HTTP_X_INTERNAL_SECRET="internal-secret",
            )
        self.assertEqual(verify.status_code, 401)

    def test_other_student_cannot_revoke(self):
        self.client.force_login(self.user_b)
        response = self.client.post(
            reverse("device-token-revoke", args=[self.token.pk])
        )
        self.assertEqual(response.status_code, 403)
        self.token.refresh_from_db()
        self.assertTrue(self.token.is_active)

    def test_list_never_returns_raw_token(self):
        self.client.force_login(self.user_a)
        response = self.client.get(reverse("device-token-list"))
        self.assertEqual(response.status_code, 200)
        body = response.content.decode("utf-8")
        self.assertNotIn(self.raw, body)
        self.assertEqual(len(response.json()["tokens"]), 1)
        self.assertEqual(response.json()["tokens"][0]["device_id"], "dev-001")


class TokenStatsTests(TestCase):
    def setUp(self):
        cache.clear()
        self.user_a = _make_student("student_a", "张三")
        DeviceToken.issue(
            user=self.user_a, device_id="dev-001", auth_mode=DeviceToken.AuthMode.PASSWORD
        )

    def test_stats_requires_staff(self):
        self.client.force_login(self.user_a)
        response = self.client.get(reverse("device-token-stats"))
        self.assertEqual(response.status_code, 302)  # staff_member_required 跳登录

    def test_stats_counts_device_tokens(self):
        admin = get_user_model().objects.create_superuser(
            "admin", password="ExamplePass2026!"
        )
        self.client.force_login(admin)
        response = self.client.get(reverse("device-token-stats"))
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertEqual(data["device_tokens_active"], 1)
        self.assertEqual(data["device_tokens_revoked"], 0)
        self.assertEqual(data["device_tokens_by_auth_mode"]["password"], 1)
        # 本地测试库没有接收端日计数表，提交量给 None 而不是报错。
        self.assertIsNone(data["legacy_submissions_7d"])
        self.assertFalse(data["receiver_counts_available"])

    def test_stats_counts_devices_not_submissions(self):
        # 多设备同学生 + 撤销设备 + 无令牌学生。
        DeviceToken.issue(
            user=self.user_a, device_id="dev-002", auth_mode=DeviceToken.AuthMode.PASSWORD
        )
        token_dev1 = DeviceToken.objects.get(user=self.user_a, device_id="dev-001")
        token_dev1.revoke()
        _make_student("student_b", "李四")  # 没有任何令牌
        admin = get_user_model().objects.create_superuser(
            "admin", password="ExamplePass2026!"
        )
        self.client.force_login(admin)
        response = self.client.get(reverse("device-token-stats"))
        self.assertEqual(response.status_code, 200)
        data = response.json()
        # 设备数按 device_id 去重：dev-001 已撤销、dev-002 活跃。
        self.assertEqual(data["devices_active"], 1)
        self.assertEqual(data["devices_revoked"], 1)
        # 令牌行数仍保留（与设备数对照，证明两者口径不同）。
        self.assertEqual(data["device_tokens_active"], 1)
        self.assertEqual(data["device_tokens_revoked"], 1)
        # 学生口径：张三有活跃设备、李四无令牌；管理员不计入学生。
        self.assertEqual(data["students_total"], 2)
        self.assertEqual(data["students_with_active_device"], 1)
        self.assertEqual(data["students_without_device_token"], 1)
        # 旧令牌没有设备标识，给不出设备数：None + 原因，不编数字。
        self.assertIsNone(data["legacy_transition_devices"])
        self.assertIn("无法按设备去重", data["legacy_transition_note"])
        self.assertIsNone(data["legacy_submissions_7d"])

    def test_stats_shared_device_id_counts_once(self):
        # 两名学生在同一台设备（同一 device_id）上各领一个令牌：
        # 令牌行 2 个，设备只算 1 台。
        user_b = _make_student("student_b", "李四")
        DeviceToken.issue(
            user=user_b, device_id="dev-001", auth_mode=DeviceToken.AuthMode.PASSWORD
        )
        admin = get_user_model().objects.create_superuser(
            "admin", password="ExamplePass2026!"
        )
        self.client.force_login(admin)
        data = self.client.get(reverse("device-token-stats")).json()
        self.assertEqual(data["device_tokens_active"], 2)
        self.assertEqual(data["devices_active"], 1)
        self.assertEqual(data["students_total"], 2)
        self.assertEqual(data["students_with_active_device"], 2)
        self.assertEqual(data["students_without_device_token"], 0)
