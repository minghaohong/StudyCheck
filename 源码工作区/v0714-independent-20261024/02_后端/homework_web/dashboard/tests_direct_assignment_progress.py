# -*- coding: utf-8 -*-
"""教师端进度页“直接下发作业”区测试（2026-12-13 新增，081）。

覆盖：直接下发集合（已发布/已关闭进、草稿不进、申领建的作业不进）、
收件人按 audience.resolve_for_assignment 现算（学校全体/指定学生/
排除学生）、分桶（已完成/进行中/未开始/未到开始/进度暂不可用）、
逾期正交标记、完成率/平均进度、验证集剔除、首次提交台账、
不造申领记录、列表区+逐人详情渲染、权限（教师/只读可读、
学生 403、未登录跳登录、申领作业详情 404）。

学生姓名/学校一律用合成值；评审库与谱系清单都用临时文件
（复用 tests_library_progress 的夹具基类）。
"""
from datetime import timedelta

from django.contrib.auth import get_user_model
from django.urls import reverse

from accounts.models import Profile
from dashboard.direct_assignment_progress import (
    build_direct_assignment_progress,
    build_direct_progress,
    direct_assignments,
)
from dashboard.models import Assignment, ClaimRecord
from dashboard.tests_library_progress import (
    SCHOOL,
    LibraryProgressBase,
    _md,
    _normal_episodes,
    _url,
)


class DirectProgressBase(LibraryProgressBase):
    def make_student(self, name, school=SCHOOL):
        self._seq += 1
        user = get_user_model().objects.create_user(
            "dp_student_%d" % self._seq, password="test-pass-081",
        )
        user.profile.role = Profile.Role.STUDENT
        user.profile.school_name = school
        user.profile.student_name = name
        user.profile.save()
        return user.profile

    def make_direct(self, episodes, title="直接下发课",
                    status=Assignment.Status.PUBLISHED, school=SCHOOL,
                    opens_offset_days=None, deadline_offset_days=7):
        return Assignment.objects.create(
            title=title,
            school_name=school,
            status=status,
            created_by=self.teacher,
            source_markdown=_md(episodes) if episodes is not None else "",
            opens_at=(
                self.now + timedelta(days=opens_offset_days)
                if opens_offset_days is not None else None
            ),
            deadline_at=(
                self.now + timedelta(days=deadline_offset_days)
                if deadline_offset_days is not None else None
            ),
        )

    def direct_row(self, assignment):
        return build_direct_assignment_progress(assignment, now=self.now)["row"]

    def direct_student(self, assignment, name):
        for row in self.direct_row(assignment)["students"]:
            if row["name"] == name:
                return row
        self.fail("direct student row not found: %s" % name)


class DirectSetAndScopeTests(DirectProgressBase):
    def test_direct_set_excludes_draft_and_claim_linked(self):
        published = self.make_direct(_normal_episodes(2), title="已发布直接课")
        closed = self.make_direct(
            _normal_episodes(2, start=11), title="已关闭直接课",
            status=Assignment.Status.CLOSED,
        )
        self.make_direct(
            _normal_episodes(2, start=21), title="草稿课",
            status=Assignment.Status.DRAFT,
        )
        item = self.make_item(_normal_episodes(2, start=31), title="申领课")
        claim = self.make_claim(item, "测试学生甲")
        ids = {row.assignment_id for row in direct_assignments()}
        self.assertEqual(ids, {published.assignment_id, closed.assignment_id})
        self.assertNotIn(claim.assignment.assignment_id, ids)
        rows = build_direct_progress(now=self.now)["rows"]
        self.assertEqual({row["title"] for row in rows},
                         {"已发布直接课", "已关闭直接课"})

    def test_recipients_school_pool_specified_and_excluded(self):
        # 基类已有测试学生甲（SCHOOL）；再加乙、丙与外校丁。
        profile_b = self.make_student("测试学生乙")
        profile_c = self.make_student("测试学生丙")
        self.make_student("测试学生丁", school="外校")
        assignment = self.make_direct(_normal_episodes(2))
        row = self.direct_row(assignment)
        self.assertEqual(row["recipient_count"], 3)
        self.assertEqual({s["name"] for s in row["students"]},
                         {"测试学生甲", "测试学生乙", "测试学生丙"})
        # 指定学生：只发乙、丙，不扩散到甲。
        assignment.target_students.add(profile_b, profile_c)
        row = self.direct_row(assignment)
        self.assertEqual(row["recipient_count"], 2)
        self.assertEqual(row["scope_mode_label"], "按指定学生")
        # 排除名单再减掉丙。
        assignment.excluded_students.add(profile_c)
        row = self.direct_row(assignment)
        self.assertEqual([s["name"] for s in row["students"]], ["测试学生乙"])

    def test_no_claim_records_created(self):
        self.make_student("测试学生乙")
        assignment = self.make_direct(_normal_episodes(2))
        before = ClaimRecord.objects.count()
        self.direct_row(assignment)
        build_direct_progress(now=self.now)
        self.assertEqual(ClaimRecord.objects.count(), before)


class DirectBucketTests(DirectProgressBase):
    def test_buckets_completion_average_overdue(self):
        self.make_student("测试学生乙")
        self.make_student("测试学生丙")
        self.make_student("测试学生戊")
        episodes = _normal_episodes(4) + [("链路验证题", _url(99))]
        assignment = self.make_direct(episodes, title="分桶直接课")
        urls = [_url(i) for i in range(1, 5)]
        self.add_watched("测试学生甲", urls)
        self.add_watched("测试学生乙", urls[:2])
        # 丙什么都没做；戊看 1 集且作业已过截止（单独一份逾期作业验标记）。
        row = self.direct_row(assignment)
        self.assertEqual(row["total_episodes"], 4)
        self.assertEqual(row["filtered_episodes"], 1)
        self.assertEqual(row["recipient_count"], 4)
        self.assertEqual(row["completed_count"], 1)
        self.assertEqual(row["in_progress_count"], 1)
        self.assertEqual(row["not_started_count"], 2)
        self.assertEqual(row["completion_rate"], 25.0)
        self.assertEqual(row["average_percent"], 37.5)
        self.assertEqual(row["overdue_count"], 0)

        overdue_assignment = self.make_direct(
            _normal_episodes(4), title="逾期直接课", deadline_offset_days=-1,
        )
        self.add_watched("测试学生戊", urls[:1])
        row = self.direct_row(overdue_assignment)
        # 甲已看完不算逾期；乙/丙/戊未完成且已过截止，逾期 3 人。
        self.assertEqual(row["overdue_count"], 3)
        student = self.direct_student(overdue_assignment, "测试学生戊")
        self.assertEqual(student["bucket"], "in_progress")
        self.assertTrue(student["is_overdue"])
        self.assertFalse(
            self.direct_student(overdue_assignment, "测试学生甲")["is_overdue"]
        )

    def test_not_yet_started_and_unavailable(self):
        future = self.make_direct(
            _normal_episodes(2), title="未开放课", opens_offset_days=3,
            deadline_offset_days=17,
        )
        row = self.direct_row(future)
        self.assertEqual(row["not_yet_started_count"], 1)
        self.assertEqual(row["not_started_count"], 0)
        empty = self.make_direct(None, title="无集数课")
        row = self.direct_row(empty)
        self.assertEqual(row["total_episodes"], 0)
        self.assertEqual(row["unavailable_count"], 1)
        self.assertEqual(row["not_started_count"], 0)
        self.assertIsNone(row["average_percent"])

    def test_first_submission_from_ledger(self):
        assignment = self.make_direct(_normal_episodes(2), title="提交课")
        self.add_submission(
            "测试学生甲", assignment.assignment_id, "2026-12-10 09:30:00",
        )
        self.add_submission(
            "测试学生甲", assignment.assignment_id, "2026-12-09 08:00:00",
        )
        student = self.direct_student(assignment, "测试学生甲")
        self.assertTrue(student["has_submission"])
        self.assertEqual(student["first_submission_at"], "2026-12-09 08:00")
        self.assertEqual(student["bucket"], "in_progress")


class DirectPageTests(DirectProgressBase):
    def test_list_section_and_detail_render(self):
        self.make_student("测试学生乙")
        assignment = self.make_direct(_normal_episodes(2), title="页面直接课")
        self.add_watched("测试学生甲", [_url(1)])
        self.client.force_login(self.teacher)
        response = self.client.get(reverse("teacher-library-progress"))
        self.assertEqual(response.status_code, 200)
        html = response.content.decode("utf-8")
        self.assertIn("直接下发作业", html)
        self.assertIn("页面直接课", html)
        self.assertIn("下发人数", html)
        self.assertIn("直接下发区口径", html)
        self.assertIn("申领区口径", html)
        detail_url = reverse(
            "teacher-library-progress-direct-detail",
            kwargs={"assignment_id": assignment.assignment_id},
        )
        self.assertIn(detail_url, html)
        response = self.client.get(detail_url)
        self.assertEqual(response.status_code, 200)
        html = response.content.decode("utf-8")
        self.assertIn("测试学生甲", html)
        self.assertIn("1/2", html)
        self.assertIn("看完 1", html)
        self.assertIn("逐卡明细", html)

    def test_detail_404_for_claim_linked_and_draft(self):
        item = self.make_item(_normal_episodes(1), title="申领课")
        claim = self.make_claim(item, "测试学生甲")
        draft = self.make_direct(
            _normal_episodes(1, start=11), title="草稿课",
            status=Assignment.Status.DRAFT,
        )
        self.client.force_login(self.teacher)
        for assignment_id in (claim.assignment.assignment_id,
                              draft.assignment_id, "NOPE-404"):
            response = self.client.get(reverse(
                "teacher-library-progress-direct-detail",
                kwargs={"assignment_id": assignment_id},
            ))
            self.assertEqual(response.status_code, 404, assignment_id)

    def test_permissions(self):
        assignment = self.make_direct(_normal_episodes(1), title="权限课")
        detail_url = reverse(
            "teacher-library-progress-direct-detail",
            kwargs={"assignment_id": assignment.assignment_id},
        )
        response = self.client.get(detail_url)
        self.assertEqual(response.status_code, 302)
        self.client.force_login(self.student_user)
        self.assertEqual(self.client.get(detail_url).status_code, 403)
        self.client.force_login(self.readonly)
        self.assertEqual(self.client.get(detail_url).status_code, 200)
        self.client.force_login(self.admin)
        self.assertEqual(self.client.get(detail_url).status_code, 200)
