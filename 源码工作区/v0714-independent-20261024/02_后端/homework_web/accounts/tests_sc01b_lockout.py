# -*- coding: utf-8 -*-
"""SC-01b：登录失败锁定（django-axes 等效实现）的测试。

验收：连续 5 次输错密码后账号被锁定 15 分钟；锁定期间正确密码也被拒；
换 IP 不受影响；窗口滑出后恢复；成功登录清零；锁定期间继续输错不延长锁定期。
"""
from datetime import timedelta

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from accounts.login_lockout import is_locked
from accounts.models import LoginFailure

PASSWORD = "StrongPass123"


class LoginLockoutTest(TestCase):
    def setUp(self):
        user_model = get_user_model()
        self.user = user_model.objects.create_user("lock_teacher", password=PASSWORD)
        self.login_url = reverse("login")

    def _post_login(self, password, ip="127.0.0.1"):
        return self.client.post(
            self.login_url,
            {"username": "lock_teacher", "password": password},
            REMOTE_ADDR=ip,
        )

    def test_five_failures_lock_account(self):
        for _ in range(5):
            response = self._post_login("wrong-pass")
            self.assertEqual(response.status_code, 200)  # 登录页重渲染，未登录
        self.assertTrue(is_locked("lock_teacher", "127.0.0.1"))
        self.assertEqual(LoginFailure.objects.filter(username="lock_teacher").count(), 5)
        # 锁定期间正确密码也被拒，并给出锁定提示
        response = self._post_login(PASSWORD)
        self.assertEqual(response.status_code, 200)
        self.assertNotIn("_auth_user_id", self.client.session)
        self.assertContains(response, "已被锁定")

    def test_other_ip_not_locked(self):
        for _ in range(5):
            self._post_login("wrong-pass", ip="10.0.0.9")
        self.assertTrue(is_locked("lock_teacher", "10.0.0.9"))
        self.assertFalse(is_locked("lock_teacher", "127.0.0.1"))
        response = self._post_login(PASSWORD, ip="127.0.0.1")
        self.assertEqual(response.status_code, 302)  # 登录成功跳走

    def test_lock_expires_after_window(self):
        for _ in range(5):
            self._post_login("wrong-pass")
        self.assertTrue(is_locked("lock_teacher", "127.0.0.1"))
        LoginFailure.objects.filter(username="lock_teacher").update(
            attempted_at=timezone.now() - timedelta(minutes=16)
        )
        self.assertFalse(is_locked("lock_teacher", "127.0.0.1"))
        response = self._post_login(PASSWORD)
        self.assertEqual(response.status_code, 302)

    def test_success_clears_failures(self):
        for _ in range(3):
            self._post_login("wrong-pass")
        self.assertEqual(LoginFailure.objects.filter(username="lock_teacher").count(), 3)
        response = self._post_login(PASSWORD)
        self.assertEqual(response.status_code, 302)
        self.assertEqual(LoginFailure.objects.filter(username="lock_teacher").count(), 0)

    def test_failures_while_locked_do_not_extend_lock(self):
        for _ in range(5):
            self._post_login("wrong-pass")
        first_ids = list(
            LoginFailure.objects.filter(username="lock_teacher").values_list("id", flat=True)
        )
        for _ in range(3):
            self._post_login("wrong-pass")
        self.assertEqual(
            list(LoginFailure.objects.filter(username="lock_teacher").values_list("id", flat=True)),
            first_ids,
        )

    def test_admin_login_also_locked(self):
        """锁定在认证后端层生效：Django admin 登录同样被拒。"""
        for _ in range(5):
            self._post_login("wrong-pass")
        response = self.client.post(
            reverse("admin:login"),
            {"username": "lock_teacher", "password": PASSWORD},
            REMOTE_ADDR="127.0.0.1",
        )
        self.assertEqual(response.status_code, 200)
        self.assertNotIn("_auth_user_id", self.client.session)
