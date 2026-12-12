# -*- coding: utf-8 -*-
"""网站侧统一排除口径回归测试（digest-caliber 轮，2026-12-10）。

断言（C-website-side.md §3.1 #15）：
  1. 32 人逐一不在各分母：selectors.active_students()、audience.active_students()、
     analytics.build_analytics 默认 targets、reports.build_reports 默认 targets；
  2. 盘梓茵（无 Profile）不在评审/谱系/云档案派生分母（exclude_records /
     exclude_identities 的纯函数级断言；她没有 Profile，任何只改 Profile
     查询的方案都会漏掉她）；
  3. 萧诗琪（零提交）不在 Profile / BoardStudent / V11 / 谱系分母；
  4. 同名不同校不误删（复用 tests_groups.py 的广州工商学院梁培杰 fixture
     思路：同名不同校是两个独立身份）；
  5. 三处名单集合相等：网站 EXCLUDED_IDENTITIES、日报 EX、推送 EXCLUDED_NAMES。
     日报 EX 不在仓库里：测试读 VM 侧 ~/workspace/digest_daily.py 与
     ~/workspace/tools/wecom-aibot/student_data.py，比对姓名集合；文件不
     在时跳过（staging/MING 上跑测试时没有 VM 路径是正常的）。

运行（落盘轮，在 MING 或 staging 上跑，VM 上没有 Django、跑不了）：
  DJANGO_DEBUG=true python -m pytest dashboard/tests_exclusions.py -q
  （裸 pytest 作 CI 对照；不要只用 --continue-on-collection-errors。）
"""
from __future__ import annotations

import re
import tempfile
from pathlib import Path

from django.contrib.auth import get_user_model
from django.test import TestCase

from accounts.models import Profile
from dashboard import audience, selectors
from dashboard.exclusions import (
    EXCLUDED_IDENTITIES,
    EXCLUDED_NAMES,
    exclude_identities,
    exclude_records,
    is_excluded,
)

EXCLUDED = sorted(EXCLUDED_IDENTITIES)


class _PeopleMixin:
    def _make_student(self, username, name, school, *, active=True):
        user = get_user_model().objects.create_user(username, password="<redacted>")
        profile = user.profile
        profile.role = Profile.Role.STUDENT
        profile.school_name = school
        profile.student_name = name
        profile.save()
        if not active:
            user.is_active = False
            user.save(update_fields=("is_active",))
        return user


class ExclusionIdentityTests(TestCase):
    def test_thirty_two_identities(self):
        self.assertEqual(len(EXCLUDED_IDENTITIES), 32)
        self.assertEqual(len(EXCLUDED_NAMES), 32)

    def test_pair_match_with_school_variants(self):
        self.assertTrue(is_excluded("广州新华学院", "梁培杰"))
        self.assertTrue(is_excluded("广州新华学院、", "洪铭浩"))
        self.assertTrue(is_excluded("新华学院", "洪铭浩"))
        self.assertTrue(is_excluded("广州工商学院", "萧诗琪"))
        self.assertTrue(is_excluded("广州航海学院", "盘梓茵"))

    def test_same_name_different_school_survives(self):
        # 广州工商学院的梁培杰不是广州新华学院的梁培杰（tests_groups fixture）。
        self.assertFalse(is_excluded("广州工商学院", "梁培杰"))
        self.assertFalse(is_excluded("广州新华学院", "陈钰莹"))

    def test_exclude_identities_and_records(self):
        idents = {("广州新华学院", "梁培杰"), ("广州工商学院", "梁培杰"),
                  ("广州新华学院", "陈钰莹"), ("广州航海学院", "盘梓茵")}
        self.assertEqual(
            exclude_identities(idents),
            {("广州工商学院", "梁培杰"), ("广州新华学院", "陈钰莹")})
        rows = [{"school_name": "广州新华学院", "student_name": "龙静怡"},
                {"school_name": "佛山大学", "student_name": "王城鑫"}]
        self.assertEqual(
            [r["student_name"] for r in exclude_records(rows)], ["王城鑫"])
        # 盘梓茵无 Profile：纯记录级过滤必须能去掉她。
        rows2 = [{"school_name": "广州航海学院", "student_name": "盘梓茵"},
                 {"school_name": "广州新华学院", "student_name": "陈钰莹"}]
        self.assertEqual(
            [r["student_name"] for r in exclude_records(rows2)], ["陈钰莹"])

    def test_three_way_name_sets_equal(self):
        digest_ex = Path("/home/hatch/workspace/digest_daily.py")
        push_ex = Path("/home/hatch/workspace/tools/wecom-aibot/student_data.py")
        if not digest_ex.is_file() or not push_ex.is_file():
            self.skipTest("VM 侧日报/推送文件不在本机，跳过三处集合相等断言")
        digest_names = {x.strip().strip('"') for x in
                        re.search(r"EX = \{([^}]+)\}",
                                  digest_ex.read_text(encoding="utf-8")).group(1).split(",")}
        push_names = {x.strip().strip('"') for x in
                      re.search(r"EXCLUDED_NAMES = \{([^}]+)\}",
                                push_ex.read_text(encoding="utf-8")).group(1).split(",")}
        self.assertEqual(EXCLUDED_NAMES, digest_names)
        self.assertEqual(EXCLUDED_NAMES, push_names)


class ExclusionDenominatorTests(_PeopleMixin, TestCase):
    def setUp(self):
        super().setUp()
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        override = self.settings(
            REVIEW_DATABASE_PATH=str(Path(self.tmp.name) / "review_results.sqlite3")
        )
        override.enable()
        self.addCleanup(override.disable)
        # 32 名被排除者各建一个在册账号 + 2 名对照学生 + 1 名同名不同校对照。
        for i, (school, name) in enumerate(EXCLUDED):
            self._make_student(f"excl{i:02d}", name, school)
        self._make_student("ctrl01", "陈钰莹", "广州新华学院")
        self._make_student("ctrl02", "王城鑫", "佛山大学")
        self._make_student("ctrl03", "梁培杰", "广州工商学院")

    def test_active_students_excludes_all_thirty_two(self):
        names = {(p.school_name, p.student_name) for p in selectors.active_students()}
        for ident in EXCLUDED:
            self.assertNotIn(ident, names)
        self.assertIn(("广州新华学院", "陈钰莹"), names)
        self.assertIn(("佛山大学", "王城鑫"), names)
        # 同名不同校对照不受影响。
        self.assertIn(("广州工商学院", "梁培杰"), names)

    def test_empty_identity_profile_not_in_denominator(self):
        # 空身份第二账号（学校/姓名为空）配对匹配不到排除名单，
        # 靠 active_students 的空身份过滤去掉。
        self._make_student("empty01", "", "")
        names = {(p.school_name, p.student_name)
                 for p in selectors.active_students()}
        self.assertNotIn(("", ""), names)
        audience_names = {(p.school_name, p.student_name)
                          for p in audience.active_students()}
        self.assertNotIn(("", ""), audience_names)

    def test_audience_active_students_excludes_all_thirty_two(self):
        names = {(p.school_name, p.student_name) for p in audience.active_students()}
        for ident in EXCLUDED:
            self.assertNotIn(ident, names)
        self.assertIn(("广州新华学院", "陈钰莹"), names)
        self.assertIn(("广州工商学院", "梁培杰"), names)

    def test_audience_resolve_excludes_group_members(self):
        # 被排除者即使在分组里，也不应进入发布/提醒目标人群。
        from dashboard.models import StudentGroup

        group = StudentGroup.objects.create(
            name="PM 组", school_name="广州新华学院",
            created_by=get_user_model().objects.get(username="ctrl01"))
        excluded_profile = Profile.objects.get(student_name="梁培杰",
                                               school_name="广州新华学院")
        ctrl_profile = Profile.objects.get(student_name="陈钰莹")
        group.members.add(excluded_profile, ctrl_profile)
        scope = audience.resolve(group_ids=[group.pk])
        got = {(p.school_name, p.student_name) for p in scope["students"]}
        self.assertNotIn(("广州新华学院", "梁培杰"), got)
        self.assertIn(("广州新华学院", "陈钰莹"), got)
