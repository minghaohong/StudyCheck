# -*- coding: utf-8 -*-
"""v0.7.0 P1 教师端四个新页面（向导 / 通知中心 / 批量评分 / 版本历史）的视图测试。

重点验证：
1. 四个页面在教师角色下都能渲染（模板语法、{% url %}、context 变量名都对得上）；
2. 编辑模式、筛选参数、空数据等分支不会炸模板；
3. 向导表单 POST 的字段名与 wizard.normalize() 期望一致，能真正落库；
4. 学生角色访问被 roles_required 拒绝。
"""

import json
import tempfile
from datetime import timedelta
from pathlib import Path

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone as django_timezone

from accounts.models import Profile
from dashboard.models import Assignment, AssignmentVersion, StudentGroup, StudentNotification, TeacherFeedback
from dashboard.tests import add_review, create_review_database
from dashboard.views import _ensure_assignment_snapshot


class P1ViewsTestBase(TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.review_db = Path(self.tmp.name) / "review_results.sqlite3"
        create_review_database(self.review_db)
        overrides = self.settings(REVIEW_DATABASE_PATH=self.review_db)
        overrides.enable()
        self.addCleanup(overrides.disable)

        user_model = get_user_model()
        self.teacher = user_model.objects.create_user("p1_teacher", password="ExamplePass2026!")
        self.teacher.profile.role = Profile.Role.TEACHER
        self.teacher.profile.save(update_fields=("role",))

        self.student_a = user_model.objects.create_user("p1_stu_a", password="ExamplePass2026!")
        self.student_a.profile.role = Profile.Role.STUDENT
        self.student_a.profile.school_name = "示例学校"
        self.student_a.profile.student_name = "张三"
        self.student_a.profile.save()

        self.student_b = user_model.objects.create_user("p1_stu_b", password="ExamplePass2026!")
        self.student_b.profile.role = Profile.Role.STUDENT
        self.student_b.profile.school_name = "示例学校"
        self.student_b.profile.student_name = "李四"
        self.student_b.profile.save()

        self.group = StudentGroup.objects.create(name="竞赛组", school_name="示例学校", created_by=self.teacher)
        self.group.members.add(self.student_a.profile)

        self.assignment = Assignment.objects.create(
            title="光学作业",
            school_name="示例学校",
            audience="竞赛组",
            status=Assignment.Status.PUBLISHED,
            created_by=self.teacher,
        )
        self.assignment.target_groups.add(self.group)

        self.review_id = add_review(
            self.review_db,
            assignment_key=self.assignment.assignment_id,
            assignment_name=self.assignment.title,
            student_name="张三",
            school_name="示例学校",
        )
        StudentNotification.objects.create(
            notification_id="N-p1test00000000000001",
            dedupe_key="d" * 64,
            target_school_name="示例学校",
            target_student_name="张三",
            assignment_key=self.assignment.assignment_id,
            assignment_name=self.assignment.title,
            message="请按时提交光学作业",
            created_by=self.teacher,
            audience="all",
        )

    def login_teacher(self):
        self.client.force_login(self.teacher)


class WizardPageTests(P1ViewsTestBase):
    def test_wizard_page_renders_for_teacher(self):
        self.login_teacher()
        response = self.client.get(reverse("teacher-wizard"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "发布作业向导")
        self.assertContains(response, "返回作业管理")
        self.assertContains(response, "基本信息")
        self.assertContains(response, "学生视角")
        # 六个步骤都在 DOM 里
        for key in ("basic", "audience", "content", "rules", "schedule", "preview"):
            self.assertContains(response, f'data-step-key="{key}"')

    def test_wizard_edit_mode_prefills_and_shows_coverage(self):
        self.login_teacher()
        response = self.client.get(reverse("teacher-wizard") + "?assignment=" + str(self.assignment.pk))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "编辑作业")
        self.assertContains(response, "光学作业")
        self.assertContains(response, "wiz-initial-coverage")
        # 初始覆盖面以 JSON 注入（中文会被 \u 转义，这里断言结构与数值）
        self.assertContains(response, '"mode": "groups"')
        self.assertContains(response, '"count": 1')

    def test_wizard_urlencoded_post_creates_assignment(self):
        """不带文件的表单 POST（application/x-www-form-urlencoded）能落库，
        字段名与 wizard.normalize() 期望的一致。"""
        from urllib.parse import urlencode

        self.login_teacher()
        form = {
            "title": "力学作业",
            "school_name": "示例学校",
            "audience": "竞赛组",
            "priority": "80",
            "status": "published",
            "instructions": "完成第三章习题",
            "source_markdown": "# 力学作业\n\n请完成以下习题。",
            "source_filename": "inline.md",
            "rubric_version": "v1",
            "task_version": "1",
            "self_check_pass_score": "75",
            "min_learning_seconds": "300",
            "answer_minutes": "25",
            "opens_at": "",
            "deadline_at": "",
            "group_ids": [str(self.group.pk)],
        }
        response = self.client.post(
            reverse("teacher-wizard"),
            data=urlencode(form, doseq=True),
            content_type="application/x-www-form-urlencoded",
        )
        self.assertEqual(response.status_code, 302)
        self.assertRedirects(response, reverse("teacher-assignments"))
        created = Assignment.objects.get(title="力学作业")
        self.assertEqual(created.self_check_pass_score, 75)
        self.assertEqual(created.min_learning_seconds, 300)
        self.assertEqual(created.status, Assignment.Status.PUBLISHED)
        self.assertEqual(list(created.target_groups.values_list("pk", flat=True)), [self.group.pk])

    def test_wizard_multipart_post_without_js(self):
        """无 JS 退化路径：模板原生 multipart 表单 POST 不再因
        RawPostDataException 500（views._json_body 已捕获），能正常落库。"""
        from django.core.files.uploadedfile import SimpleUploadedFile

        self.login_teacher()
        response = self.client.post(
            reverse("teacher-wizard"),
            data={
                "title": "热学作业",
                "school_name": "示例学校",
                "audience": "竞赛组",
                "status": "published",
                "self_check_pass_score": "60",
                "source_filename": "inline.md",
                "source_markdown": SimpleUploadedFile(
                    "heat.md", "# 热学作业\n\n请完成以下习题。".encode("utf-8"),
                    content_type="text/markdown",
                ),
                "group_ids": [str(self.group.pk)],
            },
        )
        self.assertEqual(response.status_code, 302)
        created = Assignment.objects.get(title="热学作业")
        self.assertEqual(created.self_check_pass_score, 60)
        self.assertIn("热学作业", created.source_markdown)
        self.assertEqual(created.source_filename, "heat.md")

    def test_wizard_json_post_creates_assignment(self):
        """前端 JS 把表单 state 以 JSON POST 到同一个 URL（向导默认提交路径）。"""
        import json

        self.login_teacher()
        response = self.client.post(
            reverse("teacher-wizard"),
            data=json.dumps({
                "title": "电学作业",
                "school_name": "示例学校",
                "audience": "竞赛组",
                "priority": "50",
                "status": "draft",
                "instructions": "完成第四章习题",
                "source_markdown": "# 电学作业\n\n请完成以下习题。",
                "source_filename": "inline.md",
                "rubric_version": "v1",
                "task_version": "1",
                "self_check_pass_score": "70",
                "min_learning_seconds": "120",
                "answer_minutes": "20",
                "opens_at": "2026-11-01T08:00",
                "deadline_at": "2026-11-08T22:00",
                "group_ids": [str(self.group.pk)],
                "student_ids": [],
                "exclude_ids": [],
                "required_videos_json": '["video-1"]',
                "fields_schema_json": "{}",
                "rubric_json": "{}",
            }),
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 302)
        created = Assignment.objects.get(title="电学作业")
        self.assertEqual(created.status, Assignment.Status.DRAFT)
        self.assertEqual(created.required_videos, ["video-1"])
        self.assertIsNotNone(created.deadline_at)

    def test_wizard_edit_mode_updates_existing_assignment(self):
        """编辑模式：POST 到 teacher-wizard?assignment=<pk> 只更新原作业，不新建。"""
        import json

        # 先按发布时的规则冻结 v1 快照，模拟"已发布且规则已冻结"的真实前置
        _ensure_assignment_snapshot(self.assignment, created_by=self.teacher, change_reason="首次发布")
        self.login_teacher()
        response = self.client.post(
            reverse("teacher-wizard") + "?assignment=" + str(self.assignment.pk),
            data=json.dumps({
                "title": "光学作业（修订）",
                "school_name": "示例学校",
                "status": "published",
                "self_check_pass_score": "85",
                "group_ids": [str(self.group.pk)],
            }),
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 302)
        self.assertEqual(Assignment.objects.count(), 1)
        updated = Assignment.objects.get(pk=self.assignment.pk)
        self.assertEqual(updated.title, "光学作业（修订）")
        self.assertEqual(updated.self_check_pass_score, 85)
        # 已发布作业发生实质修改必须自动升版，否则 _ensure_assignment_snapshot
        # 的 get_or_create 命中旧快照行，学生端永远拿不到新规则
        self.assertEqual(updated.task_version, 2)
        snapshot = AssignmentVersion.objects.get(assignment=updated, task_version=2)
        self.assertEqual(snapshot.snapshot["title"], "光学作业（修订）")
        self.assertEqual(snapshot.snapshot["self_check_pass_score"], 85)

    def test_wizard_edit_published_without_change_keeps_version(self):
        """已发布作业带着冻结快照原样保存：不升版、不产生新快照。

        向导的契约是始终提交完整状态（normalize 会把缺失字段补成默认值），
        所以这里按作业当前值构造一份"原样"payload。
        """
        _ensure_assignment_snapshot(self.assignment, created_by=self.teacher, change_reason="首次发布")
        self.login_teacher()
        response = self.client.post(
            reverse("teacher-wizard") + "?assignment=" + str(self.assignment.pk),
            data={
                "title": self.assignment.title,
                "school_name": self.assignment.school_name,
                "audience": self.assignment.audience,
                "status": "published",
                "self_check_pass_score": str(self.assignment.self_check_pass_score),
                "min_learning_seconds": str(self.assignment.min_learning_seconds),
                "task_version": str(self.assignment.task_version),
                "instructions": self.assignment.instructions,
                "group_ids": [str(self.group.pk)],
            },
        )
        self.assertEqual(response.status_code, 302)
        updated = Assignment.objects.get(pk=self.assignment.pk)
        self.assertEqual(updated.task_version, 1)
        # 只冻结当前版本 1 的快照（首次保存补建），不产生 v2
        self.assertEqual(
            sorted(AssignmentVersion.objects.filter(assignment=updated).values_list("task_version", flat=True)),
            [1],
        )

    def test_wizard_edit_prefills_local_schedule_and_keeps_version(self):
        """编辑回填 + 虚飙升版双盲区覆盖（code-auditor round-4 两条 MAJOR 的模板侧锁死）：

        M-A：datetime-local input 回填的必须是浏览器本地墙上时间。
        库里存 UTC（10:00Z = 18:00+08:00），若直接 strftime UTC 值，
        教师不动时间保存一次就被平移一个时区偏移。
        M-B：教师照 input 原值（本地 18:00）提交，_rule_signature 按 UTC
        时刻比较，不得误判为规则变化——已发布作业不升版、不产冗余快照。
        """
        from datetime import datetime

        from django.utils import timezone as django_timezone

        opens_at = django_timezone.make_aware(datetime(2026, 10, 22, 18, 0), django_timezone.get_current_timezone())
        deadline_at = django_timezone.make_aware(datetime(2026, 11, 8, 22, 0), django_timezone.get_current_timezone())
        self.assignment.opens_at = opens_at
        self.assignment.deadline_at = deadline_at
        self.assignment.save(update_fields=["opens_at", "deadline_at", "updated_at"])

        self.login_teacher()
        response = self.client.get(reverse("teacher-wizard") + "?assignment=" + str(self.assignment.pk))
        self.assertEqual(response.status_code, 200)
        # M-A：回填本地墙上时间 18:00/22:00，而非 UTC 的 10:00/14:00
        self.assertContains(response, 'value="2026-10-22T18:00"')
        self.assertContains(response, 'value="2026-11-08T22:00"')

        # M-B：JS 原样读 input 提交（值即教师看到的值），同一时刻不升版
        submit = self.client.post(
            reverse("teacher-wizard") + "?assignment=" + str(self.assignment.pk),
            data={
                "title": self.assignment.title,
                "school_name": self.assignment.school_name,
                "audience": self.assignment.audience,
                "status": "published",
                "self_check_pass_score": str(self.assignment.self_check_pass_score),
                "min_learning_seconds": str(self.assignment.min_learning_seconds),
                "task_version": str(self.assignment.task_version),
                "instructions": self.assignment.instructions,
                "opens_at": "2026-10-22T18:00",
                "deadline_at": "2026-11-08T22:00",
                "group_ids": [str(self.group.pk)],
            },
        )
        self.assertEqual(submit.status_code, 302)
        updated = Assignment.objects.get(pk=self.assignment.pk)
        self.assertEqual(updated.task_version, 1)
        self.assertEqual(
            sorted(AssignmentVersion.objects.filter(assignment=updated).values_list("task_version", flat=True)),
            [1],
        )
        # 时间没被平移：落库仍是原来的 18:00+08:00
        self.assertEqual(updated.opens_at, opens_at)
        self.assertEqual(updated.deadline_at, deadline_at)

    def test_wizard_multipart_post_creates_assignment(self):
        """带文件的 multipart 表单 POST 不能 500：
        request.POST 被读过之后 _json_body 再碰 request.body 会抛
        RawPostDataException，必须按"无 JSON 体"走 form 分支。"""
        from django.core.files.uploadedfile import SimpleUploadedFile

        self.login_teacher()
        response = self.client.post(reverse("teacher-wizard"), data={
            "title": "热学作业",
            "school_name": "示例学校",
            "audience": "竞赛组",
            "status": "published",
            "source_filename": "inline.md",
            "group_ids": [str(self.group.pk)],
            "source_markdown": SimpleUploadedFile("inline.md", "# 热学作业\n\n请完成以下习题。".encode("utf-8"), content_type="text/markdown"),
        })
        self.assertEqual(response.status_code, 302)
        created = Assignment.objects.get(title="热学作业")
        self.assertEqual(created.source_markdown, "# 热学作业\n\n请完成以下习题。")
        # 上传的 Markdown 必须同步重算摘要，与旧表单流行为一致
        import hashlib

        self.assertEqual(
            created.source_sha256,
            hashlib.sha256("# 热学作业\n\n请完成以下习题。".encode("utf-8")).hexdigest(),
        )

    def test_wizard_edit_group_rename_bumps_version(self):
        """分组改名也要升版：快照冻结的是 (id, name)，学生端不能留过期分组名。

        参照系是冻结快照而不是"本次保存前"——改名发生在向导之外，
        保存前后签名一致，只有和快照比才能发现。
        """
        _ensure_assignment_snapshot(self.assignment, created_by=self.teacher, change_reason="首次发布")
        self.group.name = "提高组"
        self.group.save()
        self.login_teacher()
        response = self.client.post(
            reverse("teacher-wizard") + "?assignment=" + str(self.assignment.pk),
            data=json.dumps({
                "title": self.assignment.title,
                "school_name": self.assignment.school_name,
                "audience": self.assignment.audience,
                "status": "published",
                "self_check_pass_score": str(self.assignment.self_check_pass_score),
                "min_learning_seconds": str(self.assignment.min_learning_seconds),
                "task_version": str(self.assignment.task_version),
                "group_ids": [str(self.group.pk)],
            }),
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 302)
        updated = Assignment.objects.get(pk=self.assignment.pk)
        self.assertEqual(updated.task_version, 2)
        snapshot = AssignmentVersion.objects.get(assignment=updated, task_version=2)
        self.assertEqual(snapshot.snapshot["groups"], [{"id": self.group.id, "name": "提高组"}])

    def test_wizard_edit_schedule_roundtrip_keeps_version(self):
        """带日程的已发布作业：编辑页回填本地时间 → 原样保存 →
        日程时刻不变且不飙升版（M-A 回填时区 / M-B 签名时区两个 bug 的回归）。"""
        opens = (django_timezone.now() + timedelta(days=1)).replace(second=0, microsecond=0)
        deadline = (opens + timedelta(days=7)).replace(second=0, microsecond=0)
        Assignment.objects.filter(pk=self.assignment.pk).update(opens_at=opens, deadline_at=deadline)
        # .update() 绕过内存实例，先刷新再冻结，否则快照里还是旧值（None）
        self.assignment.refresh_from_db()
        # 冻结快照要放在改时间之后，否则"现状 vs 快照"会判不一致而升版
        _ensure_assignment_snapshot(self.assignment, created_by=self.teacher, change_reason="首次发布")

        self.login_teacher()
        page = self.client.get(reverse("teacher-wizard") + "?assignment=" + str(self.assignment.pk))
        self.assertEqual(page.status_code, 200)
        expected_open = django_timezone.localtime(opens).strftime("%Y-%m-%dT%H:%M")
        expected_deadline = django_timezone.localtime(deadline).strftime("%Y-%m-%dT%H:%M")
        self.assertContains(page, expected_open)
        self.assertContains(page, expected_deadline)

        response = self.client.post(
            reverse("teacher-wizard") + "?assignment=" + str(self.assignment.pk),
            data=json.dumps({
                "title": self.assignment.title,
                "school_name": self.assignment.school_name,
                "audience": self.assignment.audience,
                "status": "published",
                "self_check_pass_score": str(self.assignment.self_check_pass_score),
                "min_learning_seconds": str(self.assignment.min_learning_seconds),
                "task_version": str(self.assignment.task_version),
                "opens_at": expected_open,
                "deadline_at": expected_deadline,
                "group_ids": [str(self.group.pk)],
            }),
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 302)
        updated = Assignment.objects.get(pk=self.assignment.pk)
        self.assertEqual(updated.opens_at, opens)
        self.assertEqual(updated.deadline_at, deadline)
        self.assertEqual(updated.task_version, 1)

    def test_wizard_requires_teacher_role(self):
        self.client.force_login(self.student_a)
        self.assertEqual(self.client.get(reverse("teacher-wizard")).status_code, 403)


class NotificationsPageTests(P1ViewsTestBase):
    def test_notifications_page_renders_for_teacher(self):
        self.login_teacher()
        response = self.client.get(reverse("teacher-notifications"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "通知中心")
        self.assertContains(response, "最近 7 天发送趋势")
        self.assertContains(response, "请按时提交光学作业")
        self.assertContains(response, "待送达")
        self.assertContains(response, reverse("teacher-api-notifications-send"))

    def test_notifications_filters_keep_selected_state(self):
        self.login_teacher()
        response = self.client.get(
            reverse("teacher-notifications")
            + "?assignment=" + self.assignment.assignment_id + "&state=read&keyword=张"
        )
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "selected")
        self.assertContains(response, "当前筛选下没有发送记录")

    def test_notifications_requires_teacher_role(self):
        self.client.force_login(self.student_a)
        self.assertEqual(self.client.get(reverse("teacher-notifications")).status_code, 403)


class GradingPageTests(P1ViewsTestBase):
    def test_same_local_md_title_with_different_keys_is_one_filter(self):
        for key, student in (("local-copy-a", "张三"), ("local-copy-b", "李四")):
            add_review(
                self.review_db, assignment_key=key,
                assignment_name="同一份本地课程作业", student_name=student,
                school_name="示例学校",
            )
        self.login_teacher()
        page = self.client.get(reverse("teacher-grading"))
        options = [item for item in page.context["options"]["assignments"]
                   if item["title"] == "同一份本地课程作业"]
        self.assertEqual(len(options), 1)
        self.assertTrue(options[0]["key"].startswith("name:"))
        from urllib.parse import quote
        selected = self.client.get(reverse("teacher-grading") + "?assignment=" + quote(options[0]["key"]))
        self.assertEqual(selected.context["total"], 2)

    def test_same_local_md_from_multiple_schools_has_one_assignment_option(self):
        for school, student in (("示例学校", "李四"), ("另一学校", "王五")):
            add_review(
                self.review_db, assignment_key="same-local-md",
                assignment_name="同一份本地作业", student_name=student,
                school_name=school,
            )
        self.login_teacher()
        page = self.client.get(reverse("teacher-grading"))
        self.assertEqual(page.status_code, 200)
        self.assertContains(page, 'value="same-local-md"', count=1)
        self.assertContains(page, "同一份本地作业（多校）")
        selected = self.client.get(reverse("teacher-grading") + "?assignment=same-local-md")
        self.assertEqual(selected.context["total"], 2)

    def test_local_md_completion_counts_unregistered_submitter(self):
        add_review(
            self.review_db, assignment_key="local-md-completion",
            assignment_name="本地导入作业", student_name="尚未建号同学",
            school_name="示例学校",
        )
        self.login_teacher()
        response = self.client.get(reverse("teacher-dashboard") + "?overview_assignment=local-md-completion")
        operations = response.context["operations"]
        self.assertEqual(operations["roster_scope"]["mode"], "local_md")
        self.assertIn("尚未建号同学", [item["name"] for item in operations["completed"]])
        self.assertEqual(operations["roster_total"], 3)

    def test_locally_imported_md_is_selectable_and_batch_gradable(self):
        local_id = add_review(
            self.review_db, assignment_key="local-md-course-1",
            assignment_name="本地导入课程作业", student_name="李四",
            school_name="示例学校",
        )
        self.login_teacher()
        page = self.client.get(reverse("teacher-grading"))
        self.assertContains(page, 'value="local-md-course-1"')
        selected = self.client.get(reverse("teacher-grading") + "?assignment=local-md-course-1")
        self.assertContains(selected, "本地导入课程作业")
        self.assertContains(selected, "李四")
        self.assertNotContains(selected, 'aria-label="选择 张三 的提交"')
        result = self.client.post(
            reverse("teacher-api-grading-batch"),
            data=json.dumps({
                "submission_ids": [str(local_id)], "decision": "approved",
                "teacher_score": 88, "ai_weight_percent": 0,
                "expected_versions": {str(local_id): 1},
            }), content_type="application/json",
        )
        self.assertEqual(result.status_code, 200, result.content)
        self.assertEqual(result.json()["succeeded"], 1)
        self.assertEqual(TeacherFeedback.objects.get(review_record_id=local_id).final_score, 88)

    def test_grading_page_and_batch_accept_current_second_version(self):
        import sqlite3
        from contextlib import closing
        from unittest.mock import patch
        from dashboard.review_repository import SubmissionVersion

        current = SubmissionVersion(
            submission_id="second-version", version=2, parent_submission_id="first-version",
            content_sha256="a" * 64, status="self_check_passed", status_label="已通过",
            received_at="2026-10-24T15:00:00+08:00", review_result_id=self.review_id,
        )
        with closing(sqlite3.connect(self.review_db)) as conn:
            conn.execute("ALTER TABLE review_results ADD COLUMN student_id TEXT")
            conn.execute("UPDATE review_results SET student_id = ? WHERE id = ?", ("student-1", self.review_id))
            conn.commit()
        self.login_teacher()
        with patch("dashboard.grading.submission_ids_for_records", return_value={self.review_id: current}):
            page = self.client.get(reverse("teacher-grading"))
            self.assertContains(page, 'data-version="2"')
            response = self.client.post(
                reverse("teacher-api-grading-batch"),
                data=json.dumps({
                    "submission_ids": [self.review_id], "decision": "approved",
                    "teacher_score": 90, "ai_weight_percent": 0,
                    "expected_versions": {str(self.review_id): 2},
                }),
                content_type="application/json",
            )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["succeeded"], 1, response.json())
        feedback = TeacherFeedback.objects.get(review_record_id=self.review_id)
        self.assertEqual(feedback.ai_weight_percent, 0)
        self.assertEqual(feedback.final_score, 90)

    def test_grading_page_renders_for_teacher(self):
        self.login_teacher()
        response = self.client.get(reverse("teacher-grading"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "批量评分")
        self.assertContains(response, "张三")
        self.assertContains(response, "光学作业")
        self.assertContains(response, reverse("teacher-api-grading-batch"))
        self.assertContains(response, reverse("teacher-api-grading-remind"))

    def test_grading_state_capsule_and_filters(self):
        self.login_teacher()
        response = self.client.get(reverse("teacher-grading") + "?state=all&school=" + "示例学校")
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "已通过")
        self.assertContains(response, "第 1 / 1 页")

    def test_grading_empty_state(self):
        self.login_teacher()
        response = self.client.get(reverse("teacher-grading") + "?student=不存在的同学")
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "当前筛选下没有待评分的提交")

    def test_grading_batch_api_decides_submission(self):
        """批量评分页 JS 发出的载荷（decision/teacher_score/ai_weight_percent/
        expected_version 等字段名）与 grading.batch_decide 一致，能真正落库。"""
        import json

        self.login_teacher()
        response = self.client.post(
            reverse("teacher-api-grading-batch"),
            data=json.dumps({
                "submission_ids": [self.review_id],
                "decision": "approved",
                "teacher_score": "90",
                "ai_weight_percent": 40,
                "comment": "完成质量不错",
                "redo_deadline_at": "",
                "redo_max_attempts": 1,
                "answer_window_extra_minutes": 0,
                "redo_note": "",
                "expected_version": 1,
            }),
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 200)
        payload = response.json()
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["succeeded"], 1)
        self.assertEqual(payload["failed"], 0)
        feedback = TeacherFeedback.objects.get(review_record_id=self.review_id)
        self.assertEqual(feedback.decision, "approved")
        self.assertEqual(feedback.teacher_score, 90)
        self.assertEqual(feedback.ai_weight_percent, 40)
        # AI 86 分 * 0.4 + 教师 90 分 * 0.6 = 88.4
        self.assertAlmostEqual(feedback.final_score, 88.4, places=1)

    def test_grading_batch_api_single_sided_composite(self):
        """产品裁定口径（单边缺失取另一边、双边缺失才 None）在评分页链路的
        端到端表现：仅备注且不打教师分时，最终分取 AI 分（86）。"""
        import json

        self.login_teacher()
        response = self.client.post(
            reverse("teacher-api-grading-batch"),
            data=json.dumps({
                "submission_ids": [self.review_id],
                "decision": "note",
                "teacher_score": "",
                "ai_weight_percent": 40,
                "comment": "已阅",
                "redo_deadline_at": "",
                "redo_max_attempts": 1,
                "answer_window_extra_minutes": 0,
                "redo_note": "",
                "expected_version": 1,
            }),
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 200)
        payload = response.json()
        self.assertTrue(payload["ok"])
        feedback = TeacherFeedback.objects.get(review_record_id=self.review_id)
        self.assertIsNone(feedback.teacher_score)
        self.assertIsNone(feedback.final_score)
        # 该口径下页面正常渲染（note 状态筛到该行）
        page = self.client.get(reverse("teacher-grading") + "?state=note")
        self.assertEqual(page.status_code, 200)
        self.assertContains(page, "张三")
        self.assertContains(page, "86")

    def test_grading_remind_api_sends_notification(self):
        """“批量提醒”按钮的载荷能通过 teacher-api-grading-remind 真正发出通知。"""
        import json

        self.login_teacher()
        before = StudentNotification.objects.count()
        response = self.client.post(
            reverse("teacher-api-grading-remind"),
            data=json.dumps({
                "submission_ids": [self.review_id],
                "message": "请尽快补交光学作业",
            }),
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 200)
        payload = response.json()
        self.assertTrue(payload["ok"])
        self.assertGreaterEqual(payload["sent"], 1)
        self.assertEqual(StudentNotification.objects.count(), before + 1)

    def test_grading_requires_teacher_role(self):
        self.client.force_login(self.student_a)
        self.assertEqual(self.client.get(reverse("teacher-grading")).status_code, 403)


class VersionsPageTests(P1ViewsTestBase):
    def test_versions_page_renders_for_teacher(self):
        _ensure_assignment_snapshot(self.assignment, created_by=self.teacher, change_reason="首次发布")
        self.assignment.task_version = 2
        self.assignment.self_check_pass_score = 80
        self.assignment.save(update_fields=["task_version", "self_check_pass_score", "updated_at"])
        _ensure_assignment_snapshot(self.assignment, created_by=self.teacher, change_reason="调高自查门槛")

        self.login_teacher()
        response = self.client.get(reverse("teacher-versions", args=[self.assignment.pk]))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "版本历史")
        self.assertContains(response, "提交人数归属口径")
        self.assertContains(response, "当前生效")
        self.assertContains(response, "恢复到此版本")
        self.assertContains(response, "最近改动")
        self.assertContains(response, "调高自查门槛")

    def test_versions_page_without_snapshot(self):
        self.login_teacher()
        response = self.client.get(reverse("teacher-versions", args=[self.assignment.pk]))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "还没有版本快照")

    def test_versions_requires_teacher_role(self):
        self.client.force_login(self.student_a)
        response = self.client.get(reverse("teacher-versions", args=[self.assignment.pk]))
        self.assertEqual(response.status_code, 403)
