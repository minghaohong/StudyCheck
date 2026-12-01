# -*- coding: utf-8 -*-
"""SC-34 错误看板测试（聚合层 + 教师只读 JSON 端点）。

数据全部来自 ``telemetry.ClientEvent`` 真实入库数据，**不使用 fixture**
（``ERROR_FIXTURE_PATH`` 不存在于当前源码树，也不引入该机制）。

覆盖：
1. 错误率口径（错误事件数 / 该版本全部事件数 × 100）；
2. 分母 0 → None（版本无事件、compare_versions 任一侧无事件）；
3. Top10 指纹截断与样本脱敏（不含姓名、完整崩溃栈）；
4. 趋势日/小时桶；
5. 受影响学生去重（空白不计）；
6. compare_versions delta/direction；
7. 权限：未登录 302 / 学生 403 / 教师 200 / 管理员 200；
8. 参数校验：非法 bucket/days/limit → 400；days 窗口过滤旧事件。

路由挂载点在 ``dashboard/urls.py``（红级文件，由主控落路由 REQ-SC34-ROUTE）。
测试用本模块 ``urlpatterns``（完整站点 urlconf + 本路由）作临时 ROOT_URLCONF，
视图与正式路由用的是同一个 ``dashboard.error_dashboard.error_dashboard``。
"""
from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings
from django.urls import path

from accounts.models import Profile
from dashboard import error_analytics, error_dashboard
from homework_web import urls as _site_urls
from telemetry.models import ClientEvent

# 正式挂载点在 dashboard/urls.py（红级文件，由主控落路由 REQ-SC34-ROUTE）。测试在
# 完整站点 urlconf 之上追加同一条路径，登录跳转/角色中间件等行为与正式路由一致。
urlpatterns = [
    *_site_urls.urlpatterns,
    path(
        "teacher/api/error-dashboard",
        error_dashboard.error_dashboard,
        name="teacher-api-error-dashboard",
    ),
]

TZ_CN = timezone(timedelta(hours=8))
API = "/teacher/api/error-dashboard"


@override_settings(ROOT_URLCONF=__name__)
class ErrorAnalyticsPureTests(TestCase):
    """聚合层纯函数（借 TestCase 建库，事件以 ClientEvent 真实形态进出）。"""

    def _event(
        self,
        *,
        event_type="log",
        student_id="stu-001",
        app_version="0.12.0",
        fingerprint="fp-a",
        payload=None,
        at=datetime(2026, 11, 30, 9, 12, tzinfo=TZ_CN),
    ):
        event = ClientEvent.objects.create(
            event_type=event_type,
            student_id=student_id,
            app_version=app_version,
            fingerprint=fingerprint,
            payload=payload or {},
            dedup_key=f"dk-{uuid.uuid4().hex}",
        )
        # created_at 是 auto_now_add，显式时间走 update 落库。
        ClientEvent.objects.filter(pk=event.pk).update(created_at=at)
        return event

    def _all(self):
        return list(ClientEvent.objects.all())

    # 1 ------------------------------------------------------------------ #
    def test_version_rates_error_rate(self):
        """0.12.0：2 log + 1 crash → 1/3×100 = 33.33。"""
        self._event(event_type="log", fingerprint="fp-log1")
        self._event(event_type="log", fingerprint="fp-log2")
        self._event(event_type="crash", fingerprint="fp-crash")
        rates = error_analytics.version_rates(self._all())
        self.assertEqual(rates["0.12.0"], 33.33)

    # 2 ------------------------------------------------------------------ #
    def test_version_rates_denominator_zero_is_none(self):
        """请求的版本完全无事件 → 分母 0 → None，不编造 0.0。"""
        rates = error_analytics.version_rates([], from_version=None, to_version="9.9.9")
        self.assertEqual(rates, {"9.9.9": None})

    def test_version_rates_empty_version_not_counted(self):
        """app_version 为空的事件进不了版本口径。"""
        self._event(app_version="", fingerprint="fp-blank")
        rates = error_analytics.version_rates(self._all())
        self.assertEqual(rates, {})

    # 3 ------------------------------------------------------------------ #
    def test_top_fingerprints_truncates_to_limit(self):
        """12 个指纹只出 10 条，按 count 降序。"""
        for i in range(12):
            self._event(event_type="crash", fingerprint=f"fp-{i:02d}")
        self._event(event_type="crash", fingerprint="fp-00")  # fp-00 计 2 次
        items = error_analytics.top_fingerprints(self._all(), limit=10)
        self.assertEqual(len(items), 10)
        self.assertEqual(items[0]["fingerprint"], "fp-00")
        self.assertEqual(items[0]["count"], 2)
        self.assertEqual(items[1]["count"], 1)
        for item in items:
            self.assertIn("event_type", item)
            self.assertIn("latest_payload_sample", item)
            self.assertIn("first_seen", item)
            self.assertIn("last_seen", item)

    def test_top_fingerprints_version_filter_and_zero_limit(self):
        """version 过滤只聚合该版本；limit<=0 返回空。"""
        self._event(event_type="crash", app_version="0.12.1", fingerprint="fp-new")
        self._event(event_type="crash", app_version="0.12.0", fingerprint="fp-old")
        items = error_analytics.top_fingerprints(self._all(), version="0.12.1", limit=10)
        self.assertEqual([i["fingerprint"] for i in items], ["fp-new"])
        self.assertEqual(error_analytics.top_fingerprints(self._all(), limit=0), [])

    def test_payload_sample_sanitized(self):
        """样本不含白名单之外的键（如 student_name），堆栈整段 elided。"""
        self._event(
            event_type="crash",
            fingerprint="fp-stack",
            payload={
                "student_name": "张三",
                "error_type": "VideoDecodeError",
                "traceback": 'Traceback (most recent call last)\n  File "player.py", line 88, in play\n...',
            },
        )
        items = error_analytics.top_fingerprints(self._all(), limit=10)
        sample = items[0]["latest_payload_sample"]
        self.assertNotIn("student_name", sample)
        # traceback 不在白名单内，整键不出现——崩溃栈全文不离开服务端。
        self.assertNotIn("traceback", sample)
        self.assertEqual(sample["error_type"], "VideoDecodeError")

    # 4 ------------------------------------------------------------------ #
    def test_trend_day_and_hour_buckets(self):
        """只统计 error/crash/video_error；day/hour 桶键正确；log 不计入。"""
        self._event(event_type="crash", fingerprint="fp-c1",
                    at=datetime(2026, 11, 30, 9, 12, tzinfo=TZ_CN))
        self._event(event_type="video_error", fingerprint="fp-c2",
                    at=datetime(2026, 11, 30, 9, 40, tzinfo=TZ_CN))
        self._event(event_type="crash", fingerprint="fp-c3",
                    at=datetime(2026, 12, 1, 10, 0, tzinfo=TZ_CN))
        self._event(event_type="log", fingerprint="fp-log",
                    at=datetime(2026, 11, 30, 9, 50, tzinfo=TZ_CN))
        day = error_analytics.trend(self._all(), bucket="day")
        self.assertEqual(day, [
            {"bucket": "2026-11-30", "count": 2},
            {"bucket": "2026-12-01", "count": 1},
        ])
        hour = error_analytics.trend(self._all(), bucket="hour")
        self.assertEqual(hour, [
            {"bucket": "2026-11-30T09", "count": 2},
            {"bucket": "2026-12-01T10", "count": 1},
        ])
        with self.assertRaises(ValueError):
            error_analytics.trend(self._all(), bucket="week")

    def test_trend_version_filter(self):
        self._event(event_type="crash", app_version="0.12.1", fingerprint="fp-a")
        self._event(event_type="crash", app_version="0.12.0", fingerprint="fp-b")
        day = error_analytics.trend(self._all(), version="0.12.1", bucket="day")
        self.assertEqual(len(day), 1)

    # 5 ------------------------------------------------------------------ #
    def test_affected_students_dedup_and_blank_excluded(self):
        """同学生多事件去重；空白 student_id（匿名/未填）不计入。"""
        self._event(student_id="stu-001", fingerprint="fp-1")
        self._event(student_id="stu-001", fingerprint="fp-2")
        self._event(student_id="stu-002", fingerprint="fp-3")
        self._event(student_id="", fingerprint="fp-4")
        self._event(student_id="   ", fingerprint="fp-5")
        self.assertEqual(error_analytics.affected_students(self._all()), 2)

    # 6 ------------------------------------------------------------------ #
    def test_compare_versions_delta_and_direction(self):
        """旧版 20%（4 log+1 crash）、新版 33.33%（2 log+1 crash）→ delta +13.33、up。"""
        for _ in range(4):
            self._event(event_type="log", app_version="0.12.0", fingerprint="fp-a")
        self._event(event_type="crash", app_version="0.12.0", fingerprint="fp-b")
        for _ in range(2):
            self._event(event_type="log", app_version="0.12.1", fingerprint="fp-c")
        self._event(event_type="crash", app_version="0.12.1", fingerprint="fp-d")
        result = error_analytics.compare_versions(self._all(), "0.12.0", "0.12.1")
        self.assertEqual(result["rate_a"], 20.0)
        self.assertEqual(result["rate_b"], 33.33)
        self.assertEqual(result["delta"], 13.33)
        self.assertEqual(result["direction"], "up")

    def test_compare_versions_missing_side_is_none(self):
        """任一版本无事件 → delta/direction None，不判方向。"""
        self._event(event_type="crash", app_version="0.12.0", fingerprint="fp-a")
        result = error_analytics.compare_versions(self._all(), "0.12.0", "9.9.9")
        self.assertEqual(result["rate_a"], 100.0)  # 有事件一侧照常出率
        self.assertIsNone(result["rate_b"])  # 9.9.9 无事件 → 分母 0 → None
        self.assertIsNone(result["delta"])
        self.assertIsNone(result["direction"])

    def test_default_version_pair_picks_latest_two(self):
        """默认配对取版本号最高的两个：0.12.9 / 0.12.10 / 0.13.0 -> (0.12.10, 0.13.0)"""
        for ver in ("0.12.9", "0.12.10", "0.13.0"):
            self._event(event_type="log", app_version=ver, fingerprint=f"fp-{ver}")
        pair = error_analytics.default_version_pair(self._all())
        self.assertEqual(pair, ("0.12.10", "0.13.0"))

    def test_default_version_pair_none_when_single_version(self):
        """只有一个版本时默认配对为 None"""
        self._event(event_type="log", app_version="0.12.0", fingerprint="fp-only")
        self.assertIsNone(error_analytics.default_version_pair(self._all()))
        self.assertIsNone(error_analytics.default_version_pair([]))


@override_settings(ROOT_URLCONF=__name__)
class ErrorDashboardApiTests(TestCase):
    """教师只读 JSON 端点：权限、参数校验、窗口与脱敏。"""

    def setUp(self):
        self.teacher = self._make_user("teacher-sc34", role="teacher", staff=True)
        self.admin = self._make_user("admin-sc34", role="admin", staff=True)
        self.student = self._make_user("student-sc34", role="student", staff=False)

    def _make_user(self, username: str, *, role: str, staff: bool = False):
        user = get_user_model().objects.create_user(
            username, password="ExamplePass2026!", is_staff=staff
        )
        profile = user.profile
        profile.role = role
        profile.save()
        return user

    def _event(
        self,
        *,
        event_type="log",
        student_id="stu-001",
        app_version="0.12.0",
        fingerprint="fp-a",
        payload=None,
        at=None,
    ):
        event = ClientEvent.objects.create(
            event_type=event_type,
            student_id=student_id,
            app_version=app_version,
            fingerprint=fingerprint,
            payload=payload or {},
            dedup_key=f"dk-{uuid.uuid4().hex}",
        )
        if at is not None:
            ClientEvent.objects.filter(pk=event.pk).update(created_at=at)
        return event

    # 7 ------------------------------------------------------------------ #
    def test_anonymous_redirects_to_login(self):
        response = self.client.get(API)
        self.assertEqual(response.status_code, 302)
        self.assertIn("login", response["Location"])

    def test_student_forbidden(self):
        self.client.force_login(self.student)
        response = self.client.get(API)
        self.assertEqual(response.status_code, 403)

    def test_teacher_gets_200_with_expected_keys(self):
        self._event(event_type="log", app_version="0.12.0", fingerprint="fp-1")
        self._event(event_type="crash", app_version="0.12.0", fingerprint="fp-2",
                    student_id="stu-002")
        self._event(event_type="log", app_version="0.12.1", fingerprint="fp-3")
        self.client.force_login(self.teacher)
        response = self.client.get(API)
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertEqual(data["schema"], "studycheck.error_dashboard.v1")
        self.assertEqual(data["event_total"], 3)
        # 错误率按版本内口径：0.12.0 有 2 条事件、1 条 crash → 50%。
        self.assertEqual(data["rates"]["0.12.0"], 50.0)
        self.assertEqual(data["affected_students"], 2)
        # SC-34 #5 默认版本配对：不带 from/to 时自动对比最新两个版本
        # 0.12.0: 1 log + 1 crash -> 50.0；0.12.1: 1 log -> 0.0
        compare = data["compare"]
        self.assertEqual(compare["a"], "0.12.0")
        self.assertEqual(compare["b"], "0.12.1")
        self.assertEqual(compare["rate_a"], 50.0)
        self.assertEqual(compare["rate_b"], 0.0)
        self.assertEqual(compare["delta"], -50.0)
        self.assertEqual(compare["direction"], "down")
        self.assertIn("error_rate_definition", data)

    def test_admin_gets_200_and_compare_paired(self):
        self._event(event_type="log", app_version="0.12.0", fingerprint="fp-1")
        self._event(event_type="crash", app_version="0.12.1", fingerprint="fp-2")
        self.client.force_login(self.admin)
        response = self.client.get(API, {"from_version": "0.12.0", "to_version": "0.12.1"})
        self.assertEqual(response.status_code, 200)
        compare = response.json()["compare"]
        self.assertEqual(compare["rate_a"], 0.0)
        self.assertEqual(compare["rate_b"], 100.0)
        self.assertEqual(compare["direction"], "up")

    # 8 ------------------------------------------------------------------ #
    def test_single_version_no_default_compare(self):
        """只有一个版本时，不带 from/to 也不给 compare（无可比对的对子）"""
        self._event(event_type="log", app_version="0.12.0", fingerprint="fp-1")
        self._event(event_type="crash", app_version="0.12.0", fingerprint="fp-2")
        self.client.force_login(self.teacher)
        response = self.client.get(API)
        self.assertEqual(response.status_code, 200)
        self.assertIsNone(response.json()["compare"])

    def test_invalid_params_return_400(self):
        self.client.force_login(self.teacher)
        for params in (
            {"bucket": "week"},
            {"days": "abc"},
            {"limit": "0"},
            {"days": "0"},
        ):
            with self.subTest(params=params):
                response = self.client.get(API, params)
                self.assertEqual(response.status_code, 400)

    def test_days_window_filters_old_events(self):
        self._event(fingerprint="fp-fresh")
        old = datetime.now(TZ_CN) - timedelta(days=60)
        self._event(fingerprint="fp-old", at=old)
        self.client.force_login(self.teacher)
        response = self.client.get(API)  # 默认 30 天
        self.assertEqual(response.json()["event_total"], 1)
        response = self.client.get(API, {"days": 90})
        self.assertEqual(response.json()["event_total"], 2)

    def test_post_not_allowed(self):
        self.client.force_login(self.teacher)
        response = self.client.post(API)
        self.assertEqual(response.status_code, 405)
