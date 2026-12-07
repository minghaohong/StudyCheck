# -*- coding: utf-8 -*-
"""SC-33 #2 后台配置接口回归测试。

覆盖 verify 表 FAIL 行要求的"后台改参数 → 查审计记录"闭环：

1. 未登录 GET → 302 跳登录；
2. student GET → 403；
3. teacher GET → 当前参数（默认值）、配置路径可见；
4. POST 非法字段 / 越界 → 400，且不写配置、不写审计；
5. POST 合法 → before/after 正确、配置文件落盘、审计新增一条
   （actor/changes/reason 与 receiver update_decision_params 契约一致）；
6. 再次修改 → 审计追加第二条，GET 的 last_audit 指向最新一条。

路由挂载点在 ``dashboard/urls.py``（红级文件，由主控落路由 REQ-GATE33）。
测试用本模块 ``urlpatterns``（完整站点 urlconf + 本路由）作临时 ROOT_URLCONF，
视图与正式路由用的是同一个 ``dashboard.sc33_config.sc33_params``。
"""
from __future__ import annotations

import json
import os
import sys
import tempfile
from pathlib import Path
from unittest import mock

from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings
from django.urls import path

from accounts.models import Profile
from dashboard import sc33_config
from dashboard.sc33_config import decision_params_path, sc33_params
from homework_web import urls as _site_urls

# 正式挂载点在 dashboard/urls.py（红级文件，由主控落路由 REQ-GATE33）。测试在
# 完整站点 urlconf 之上追加同一条路径，登录跳转/角色中间件等行为与正式路由一致。
urlpatterns = [*_site_urls.urlpatterns,
               path("teacher/api/sc33-params", sc33_params, name="teacher-api-sc33-params")]

# receiver 源码目录：02_后端/receiver（本文件在 02_后端/homework_web/dashboard/）。
_RECEIVER_DIR = Path(__file__).resolve().parents[2] / "receiver"


@override_settings(ROOT_URLCONF=__name__)
class Sc33ParamsApiTests(TestCase):
    """SC-33 #2：参数可配 + 修改有审计记录（后端入口层）。"""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.config_path = Path(self.tmp.name) / "timer_decision_config.json"
        self.audit_path = self.config_path.with_suffix(".audit.jsonl")
        patcher = mock.patch.dict(
            os.environ,
            {
                sc33_config.CONFIG_PATH_ENV: str(self.config_path),
                sc33_config.RECEIVER_DIR_ENV: str(_RECEIVER_DIR),
            },
        )
        patcher.start()
        self.addCleanup(patcher.stop)
        self.api = "/teacher/api/sc33-params"

    # ---- 账号工厂 ----
    def _make_user(self, username: str, *, role: str, staff: bool = False):
        user = get_user_model().objects.create_user(
            username, password="ExamplePass2026!", is_staff=staff
        )
        profile = user.profile
        profile.role = role
        profile.save()
        return user

    def _post(self, updates, *, reason="", username=None):
        payload = {"updates": updates}
        if reason:
            payload["reason"] = reason
        return self.client.post(
            self.api, json.dumps(payload), content_type="application/json"
        )

    # ---- 权限 ----
    def test_get_requires_login(self):
        response = self.client.get(self.api)
        self.assertEqual(response.status_code, 302)
        self.assertIn("login", response["Location"])

    def test_student_get_forbidden(self):
        self._make_user("sc33学生甲", role=Profile.Role.STUDENT)
        self.client.force_login(get_user_model().objects.get(username="sc33学生甲"))
        response = self.client.get(self.api)
        self.assertEqual(response.status_code, 403)

    def test_student_post_forbidden(self):
        self._make_user("sc33学生乙", role=Profile.Role.STUDENT)
        self.client.force_login(get_user_model().objects.get(username="sc33学生乙"))
        response = self._post({"gap_seconds": 25.0})
        self.assertEqual(response.status_code, 403)
        self.assertFalse(self.config_path.exists())
        self.assertFalse(self.audit_path.exists())

    # ---- GET 只读 ----
    def test_teacher_get_returns_defaults_and_paths(self):
        self._make_user("sc33教师甲", role=Profile.Role.TEACHER)
        self.client.force_login(get_user_model().objects.get(username="sc33教师甲"))
        response = self.client.get(self.api)
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertTrue(data["ok"])
        self.assertEqual(
            data["params"],
            {
                "interaction_idle_seconds": 120.0,
                "max_speed": 2.0,
                "max_repeat_per_segment": 2,
                "gap_seconds": 30.0,
                "missing_field_policy": "conservative",
                # A 轨新增：单日上限 12 小时 + 位置冻结窗口 120 秒（默认值）。
                "daily_cap_seconds": 43200.0,
                "position_freeze_window_seconds": 120.0,
            },
        )
        self.assertEqual(data["config_path"], str(decision_params_path()))
        self.assertIsNone(data["last_audit"])  # 尚无任何修改
        self.assertFalse(self.config_path.exists())  # GET 不写文件

    def test_staff_can_get_and_post(self):
        self._make_user("sc33管理员甲", role=Profile.Role.STUDENT, staff=True)
        self.client.force_login(get_user_model().objects.get(username="sc33管理员甲"))
        self.assertEqual(self.client.get(self.api).status_code, 200)
        response = self._post({"gap_seconds": 20.0}, reason="管理员收紧")
        self.assertEqual(response.status_code, 200)

    # ---- POST 校验拒绝 ----
    def test_unknown_field_returns_400_and_writes_nothing(self):
        self._make_user("sc33教师乙", role=Profile.Role.TEACHER)
        self.client.force_login(get_user_model().objects.get(username="sc33教师乙"))
        response = self._post({"unknown_param": 1})
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.json()["error"], "invalid_params")
        self.assertFalse(self.config_path.exists())
        self.assertFalse(self.audit_path.exists())

    def test_out_of_range_returns_400(self):
        self._make_user("sc33教师丙", role=Profile.Role.TEACHER)
        self.client.force_login(get_user_model().objects.get(username="sc33教师丙"))
        for bad in ({"max_speed": -1}, {"gap_seconds": 0}, {"max_repeat_per_segment": 0}):
            response = self._post(bad)
            self.assertEqual(response.status_code, 400, msg=str(bad))
        self.assertFalse(self.config_path.exists())
        self.assertFalse(self.audit_path.exists())

    def test_bad_missing_field_policy_returns_400(self):
        self._make_user("sc33教师丁", role=Profile.Role.TEACHER)
        self.client.force_login(get_user_model().objects.get(username="sc33教师丁"))
        response = self._post({"missing_field_policy": "bogus"})
        self.assertEqual(response.status_code, 400)
        self.assertFalse(self.audit_path.exists())

    def test_empty_updates_returns_400(self):
        self._make_user("sc33教师戊", role=Profile.Role.TEACHER)
        self.client.force_login(get_user_model().objects.get(username="sc33教师戊"))
        self.assertEqual(self._post({}).status_code, 400)

    # ---- POST 合法修改 + 审计 ----
    def test_valid_update_returns_before_after_and_writes_config(self):
        self._make_user("sc33教师己", role=Profile.Role.TEACHER)
        self.client.force_login(get_user_model().objects.get(username="sc33教师己"))
        response = self._post({"gap_seconds": 25.0}, reason="调空档阈值")
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertTrue(data["ok"])
        self.assertEqual(data["before"]["gap_seconds"], 30.0)
        self.assertEqual(data["after"]["gap_seconds"], 25.0)
        # 其余参数未被波及
        self.assertEqual(data["after"]["max_speed"], 2.0)
        # 配置文件落盘，且 receiver 的 load 读回一致
        stored = json.loads(self.config_path.read_text(encoding="utf-8"))
        self.assertEqual(stored["params"]["gap_seconds"], 25.0)

    def test_audit_record_written_per_change(self):
        self._make_user("sc33教师庚", role=Profile.Role.TEACHER)
        self.client.force_login(get_user_model().objects.get(username="sc33教师庚"))
        self._post({"gap_seconds": 25.0}, reason="调空档阈值")
        self.assertTrue(self.audit_path.exists())
        lines = self.audit_path.read_text(encoding="utf-8").strip().splitlines()
        self.assertEqual(len(lines), 1)
        record = json.loads(lines[0])
        self.assertEqual(record["actor"], "sc33教师庚")
        self.assertEqual(record["reason"], "调空档阈值")
        self.assertEqual(record["changes"]["gap_seconds"], {"from": 30.0, "to": 25.0})
        self.assertIn("changed_at", record)

        # 第二次修改追加第二条，不是覆盖
        self._post({"max_speed": 1.5}, reason="收紧倍速")
        lines = self.audit_path.read_text(encoding="utf-8").strip().splitlines()
        self.assertEqual(len(lines), 2)
        self.assertEqual(json.loads(lines[1])["changes"]["max_speed"], {"from": 2.0, "to": 1.5})

        # GET 的 last_audit 指向最新一条
        latest = self.client.get(self.api).json()["last_audit"]
        self.assertEqual(latest["actor"], "sc33教师庚")
        self.assertEqual(latest["changes"]["max_speed"]["to"], 1.5)


# ---- 管理命令入口（与 HTTP 入口同一委托、同一审计）----
from io import StringIO

from django.core.management import CommandError, call_command


class Sc33ParamsCommandTests(TestCase):
    """SC-33 #2：管理命令是第二种后台入口（路由在红级文件、待主控落时先用它改参数）。"""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.config_path = Path(self.tmp.name) / "timer_decision_config.json"
        self.audit_path = self.config_path.with_suffix(".audit.jsonl")
        patcher = mock.patch.dict(
            os.environ,
            {
                sc33_config.CONFIG_PATH_ENV: str(self.config_path),
                sc33_config.RECEIVER_DIR_ENV: str(_RECEIVER_DIR),
            },
        )
        patcher.start()
        self.addCleanup(patcher.stop)

    def _run(self, *argv, **kwargs):
        out = StringIO()
        call_command("sc33_params", *argv, stdout=out, **kwargs)
        return out.getvalue()

    def test_get_prints_defaults_and_paths(self):
        data = json.loads(self._run("get"))
        self.assertEqual(data["rule_version"], "sc33-r1")
        self.assertEqual(data["params"]["gap_seconds"], 30.0)
        self.assertEqual(data["params"]["max_speed"], 2.0)
        self.assertEqual(data["config_path"], str(self.config_path))
        self.assertIsNone(data["last_audit"])
        self.assertFalse(self.config_path.exists())  # get 不写文件

    def test_set_writes_config_and_audit(self):
        data = json.loads(self._run(
            "set", "--set", "gap_seconds=25", "--reason", "调空档阈值", "--actor", "sc33教师甲",
        ))
        self.assertTrue(data["ok"])
        self.assertEqual(data["before"]["gap_seconds"], 30.0)
        self.assertEqual(data["after"]["gap_seconds"], 25.0)
        stored = json.loads(self.config_path.read_text(encoding="utf-8"))
        self.assertEqual(stored["params"]["gap_seconds"], 25.0)
        lines = self.audit_path.read_text(encoding="utf-8").strip().splitlines()
        self.assertEqual(len(lines), 1)
        record = json.loads(lines[0])
        self.assertEqual(record["actor"], "sc33教师甲")
        self.assertEqual(record["reason"], "调空档阈值")
        self.assertEqual(record["changes"]["gap_seconds"], {"from": 30.0, "to": 25.0})

    def test_set_invalid_writes_nothing(self):
        with self.assertRaises(CommandError):
            self._run("set", "--set", "gap_seconds=0", "--actor", "sc33教师甲")
        with self.assertRaises(CommandError):
            self._run("set", "--set", "unknown_param=1", "--actor", "sc33教师甲")
        self.assertFalse(self.config_path.exists())
        self.assertFalse(self.audit_path.exists())

    def test_set_requires_actor(self):
        with self.assertRaises(CommandError):
            self._run("set", "--set", "gap_seconds=25")

    def test_audit_lists_records(self):
        self._run("set", "--set", "gap_seconds=25", "--reason", "调空档阈值", "--actor", "sc33教师甲")
        self._run("set", "--set", "max_speed=1.5", "--reason", "收紧倍速", "--actor", "sc33教师甲")
        out = self._run("audit", "--last", "5")
        records = [json.loads(line) for line in out.strip().splitlines()]
        self.assertEqual(len(records), 2)
        self.assertEqual(records[1]["changes"]["max_speed"], {"from": 2.0, "to": 1.5})

    def test_get_without_receiver_dir_env_uses_project_layout(self):
        # SC33_RECEIVER_DIR 未设置时走 homework_web/project_layout 定位接收端；
        # 旧写法 `from . import project_layout` 在此必报 ImportError。
        cached = sys.modules.pop(sc33_config._TIMER_STORE_MODULE, None)
        try:
            with mock.patch.dict(os.environ, {sc33_config.CONFIG_PATH_ENV: str(self.config_path)}):
                os.environ.pop(sc33_config.RECEIVER_DIR_ENV, None)
                data = json.loads(self._run("get"))
            self.assertEqual(data["params"]["gap_seconds"], 30.0)
        finally:
            if cached is not None:
                sys.modules[sc33_config._TIMER_STORE_MODULE] = cached
            else:
                sys.modules.pop(sc33_config._TIMER_STORE_MODULE, None)
