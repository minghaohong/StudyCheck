import hashlib
import io
import json
import sqlite3
import tempfile
import zipfile
from contextlib import closing
from pathlib import Path
from unittest import mock

from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from django.urls import reverse

from accounts.models import Profile
from dashboard.models import Assignment, StudentNotification, TeacherFeedback


def create_review_database(path: Path) -> None:
    with closing(sqlite3.connect(path)) as conn:
        conn.execute(
            """
            CREATE TABLE review_results (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                school_name TEXT NOT NULL,
                student_name TEXT NOT NULL,
                assignment_name TEXT NOT NULL,
                assignment_key TEXT NOT NULL,
                learning_day_key TEXT NOT NULL,
                learning_day_label TEXT NOT NULL,
                checked_at TEXT NOT NULL,
                score REAL NOT NULL,
                max_score REAL NOT NULL,
                status TEXT NOT NULL,
                summary TEXT,
                issues_json TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE review_attachments (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                review_result_id INTEGER NOT NULL,
                upload_id TEXT NOT NULL,
                original_name TEXT NOT NULL,
                stored_name TEXT NOT NULL,
                content_type TEXT NOT NULL,
                size_bytes INTEGER NOT NULL,
                sha256 TEXT NOT NULL,
                created_at TEXT NOT NULL
            )
            """
        )
        conn.commit()


def add_review(
    path: Path,
    *,
    school_name: str = "示例学校",
    student_name: str = "张三",
    assignment_name: str = "光学作业",
    assignment_key: str = "optics-01",
    learning_day_key: str = "day-1",
    learning_day_label: str = "第 1 天",
    checked_at: str = "2026-08-20T09:00:00+08:00",
    updated_at: str = "2026-08-20T09:01:00+08:00",
    score: float = 86,
    max_score: float = 100,
    status: str = "passed",
    summary: str = "整体完成较好。",
    issues=None,
) -> int:
    issues_value = [] if issues is None else issues
    issues_json = issues_value if isinstance(issues_value, str) else json.dumps(issues_value, ensure_ascii=False)
    with closing(sqlite3.connect(path)) as conn:
        cursor = conn.execute(
            """
            INSERT INTO review_results (
                school_name, student_name, assignment_name, assignment_key,
                learning_day_key, learning_day_label, checked_at, score,
                max_score, status, summary, issues_json, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                school_name,
                student_name,
                assignment_name,
                assignment_key,
                learning_day_key,
                learning_day_label,
                checked_at,
                score,
                max_score,
                status,
                summary,
                issues_json,
                updated_at,
            ),
        )
        conn.commit()
        return int(cursor.lastrowid)


def add_attachment(
    path: Path,
    review_result_id: int,
    *,
    original_name: str = "作业照片.png",
    stored_name: str = "stored-photo.png",
    content_type: str = "image/png",
    size_bytes: int = 16,
) -> int:
    with closing(sqlite3.connect(path)) as conn:
        cursor = conn.execute(
            """
            INSERT INTO review_attachments (
                review_result_id, upload_id, original_name, stored_name,
                content_type, size_bytes, sha256, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                review_result_id,
                "test-upload",
                original_name,
                stored_name,
                content_type,
                size_bytes,
                "0" * 64,
                "2026-08-20T09:01:00+08:00",
            ),
        )
        conn.commit()
        return int(cursor.lastrowid)


class TemporaryReviewDatabaseMixin:
    def setUp(self):
        super().setUp()
        self.temporary_directory = tempfile.TemporaryDirectory()
        self.review_database_path = Path(self.temporary_directory.name) / "review_results.sqlite3"
        self.submission_files_dir = Path(self.temporary_directory.name) / "submission_files"
        self.submission_files_dir.mkdir()
        create_review_database(self.review_database_path)

    def tearDown(self):
        self.temporary_directory.cleanup()
        super().tearDown()


class ReviewRepositoryTests(TemporaryReviewDatabaseMixin, TestCase):
    def test_student_query_matches_school_and_name_and_keeps_each_days_latest_record(self):
        from .review_repository import list_student_records

        add_review(self.review_database_path, summary="第一天旧提交", updated_at="2026-08-20T09:01:00+08:00")
        add_review(
            self.review_database_path,
            summary="第一天最新提交",
            score=92,
            updated_at="2026-08-20T10:01:00+08:00",
        )
        add_review(
            self.review_database_path,
            learning_day_key="day-2",
            learning_day_label="第 2 天",
            summary="第二天提交",
            checked_at="2026-08-21T09:00:00+08:00",
            updated_at="2026-08-21T09:01:00+08:00",
        )
        add_review(self.review_database_path, student_name="李四", summary="同校其他学生")
        add_review(self.review_database_path, school_name="其他学校", summary="同名其他学校")

        page = list_student_records(self.review_database_path, "示例学校", "张三", page=1, per_page=20)

        self.assertEqual(page.total_count, 2)
        self.assertEqual([record.summary for record in page.records], ["第二天提交", "第一天最新提交"])
        self.assertEqual([record.learning_day_label for record in page.records], ["第 2 天", "第 1 天"])

    def test_teacher_query_combines_filters_and_normalizes_large_page(self):
        from .review_repository import list_teacher_records

        add_review(self.review_database_path, status="passed")
        add_review(
            self.review_database_path,
            school_name="第二学校",
            student_name="李四",
            assignment_name="编程作业",
            assignment_key="code-01",
            status="warning",
            updated_at="2026-08-21T09:01:00+08:00",
        )

        page = list_teacher_records(
            self.review_database_path,
            filters={
                "school": "第二",
                "assignment": "编程",
                "student": "李",
                "learning_day": "第 1 天",
                "status": "warning",
            },
            page=99,
            per_page=50,
        )

        self.assertEqual(page.page_number, 1)
        self.assertEqual(page.total_count, 1)
        self.assertEqual(page.records[0].student_name, "李四")

    def test_invalid_issues_json_becomes_empty_list(self):
        from .review_repository import get_record

        record_id = add_review(self.review_database_path, issues="not-json")

        record = get_record(self.review_database_path, record_id)

        self.assertIsNotNone(record)
        self.assertEqual(record.issues, ())

    def test_missing_database_raises_safe_repository_error(self):
        from .review_repository import ReviewDataError, list_teacher_records

        missing_path = Path(self.temporary_directory.name) / "missing.sqlite3"

        with self.assertRaises(ReviewDataError) as error:
            list_teacher_records(missing_path, filters={}, page=1, per_page=50)

        self.assertEqual(error.exception.code, "database_unavailable")

    def test_queries_do_not_change_database_file(self):
        from .review_repository import list_student_records

        add_review(self.review_database_path)
        before = hashlib.sha256(self.review_database_path.read_bytes()).hexdigest()

        list_student_records(self.review_database_path, "示例学校", "张三", page=1, per_page=20)

        after = hashlib.sha256(self.review_database_path.read_bytes()).hexdigest()
        self.assertEqual(after, before)


class ReviewDashboardTests(TemporaryReviewDatabaseMixin, TestCase):
    def setUp(self):
        super().setUp()
        self.review_settings = self.settings(
            REVIEW_DATABASE_PATH=self.review_database_path,
            SUBMISSION_FILES_DIR=self.submission_files_dir,
        )
        self.review_settings.enable()
        self.addCleanup(self.review_settings.disable)

        self.student = get_user_model().objects.create_user("review_student", password="ExamplePass2026!")
        self.student.profile.school_name = "示例学校"
        self.student.profile.student_name = "张三"
        self.student.profile.save(update_fields=("school_name", "student_name"))

        self.missing_student = get_user_model().objects.create_user("missing_student", password="ExamplePass2026!")
        self.missing_student.profile.school_name = "示例学校"
        self.missing_student.profile.student_name = "李四"
        self.missing_student.profile.save(update_fields=("school_name", "student_name"))

        self.teacher = get_user_model().objects.create_user("review_teacher", password="ExamplePass2026!")
        self.teacher.profile.role = Profile.Role.TEACHER
        self.teacher.profile.save(update_fields=("role",))

        self.admin = get_user_model().objects.create_user("review_admin", password="ExamplePass2026!")
        self.admin.profile.role = Profile.Role.ADMIN
        self.admin.profile.save(update_fields=("role",))

        self.own_record_id = add_review(self.review_database_path, summary="本人评审结果")
        self.other_record_id = add_review(
            self.review_database_path,
            student_name="李四",
            summary="其他学生评审结果",
            updated_at="2026-08-21T09:01:00+08:00",
        )

    def test_student_dashboard_only_contains_matching_school_and_name(self):
        self.client.force_login(self.student)

        response = self.client.get(reverse("student-dashboard"))

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context["review_page"].total_count, 1)
        self.assertEqual(response.context["review_page"].records[0].summary, "本人评审结果")
        self.assertFalse(response.context["data_error"])
        self.assertFalse(response.context["profile_incomplete"])

    def test_teacher_dashboard_can_filter_all_students(self):
        self.client.force_login(self.teacher)

        response = self.client.get(
            reverse("teacher-dashboard"),
            {"student": "李", "learning_day": "第 1 天", "status": "passed"},
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context["review_page"].total_count, 1)
        self.assertEqual(response.context["review_page"].records[0].student_name, "李四")
        self.assertEqual(response.context["filters"]["student"], "李")
        self.assertEqual(response.context["filters"]["learning_day"], "第 1 天")
        self.assertEqual(response.context["overview_metrics"]["submissions"], 2)
        self.assertEqual(response.context["overview_metrics"]["students"], 2)

    def test_student_cannot_open_another_students_detail(self):
        self.client.force_login(self.student)

        own_response = self.client.get(reverse("submission-detail", args=(self.own_record_id,)))
        other_response = self.client.get(reverse("submission-detail", args=(self.other_record_id,)))

        self.assertEqual(own_response.status_code, 200)
        self.assertEqual(own_response.context["record"].id, self.own_record_id)
        self.assertEqual(other_response.status_code, 403)

    def test_teacher_can_open_any_students_detail(self):
        self.client.force_login(self.teacher)

        response = self.client.get(reverse("submission-detail", args=(self.other_record_id,)))

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context["record"].student_name, "李四")

    def test_authorized_users_can_read_only_permitted_submission_photos(self):
        image_content = b"\x89PNG\r\n\x1a\nsynthetic-image"
        stored_name = "own-photo.png"
        (self.submission_files_dir / stored_name).write_bytes(image_content)
        attachment_id = add_attachment(
            self.review_database_path,
            self.own_record_id,
            stored_name=stored_name,
            size_bytes=len(image_content),
        )
        url = reverse("submission-attachment", args=(self.own_record_id, attachment_id))

        self.client.force_login(self.student)
        student_response = self.client.get(url)
        self.assertEqual(student_response.status_code, 200)
        self.assertEqual(b"".join(student_response.streaming_content), image_content)
        self.assertEqual(student_response["Content-Type"], "image/png")

        for user in (self.teacher, self.admin):
            self.client.force_login(user)
            response = self.client.get(url)
            self.assertEqual(response.status_code, 200)
            self.assertEqual(b"".join(response.streaming_content), image_content)

    def test_student_cannot_read_another_students_photo(self):
        stored_name = "other-photo.png"
        (self.submission_files_dir / stored_name).write_bytes(b"\x89PNG\r\n\x1a\nother")
        attachment_id = add_attachment(
            self.review_database_path,
            self.other_record_id,
            stored_name=stored_name,
        )
        self.client.force_login(self.student)

        response = self.client.get(
            reverse("submission-attachment", args=(self.other_record_id, attachment_id))
        )

        self.assertEqual(response.status_code, 403)

    def test_attachment_must_belong_to_the_submission_in_the_url(self):
        attachment_id = add_attachment(self.review_database_path, self.own_record_id)
        self.client.force_login(self.teacher)

        response = self.client.get(
            reverse("submission-attachment", args=(self.other_record_id, attachment_id))
        )

        self.assertEqual(response.status_code, 404)

    def test_attachment_path_cannot_escape_storage_directory(self):
        outside_file = Path(self.temporary_directory.name) / "outside.png"
        outside_file.write_bytes(b"\x89PNG\r\n\x1a\noutside")
        attachment_id = add_attachment(
            self.review_database_path,
            self.own_record_id,
            stored_name="../outside.png",
        )
        self.client.force_login(self.student)

        response = self.client.get(
            reverse("submission-attachment", args=(self.own_record_id, attachment_id))
        )

        self.assertEqual(response.status_code, 404)
        self.assertTrue(outside_file.exists())

    def test_incomplete_student_profile_does_not_run_broad_query(self):
        self.student.profile.student_name = ""
        self.student.profile.save(update_fields=("student_name",))
        self.client.force_login(self.student)

        response = self.client.get(reverse("student-dashboard"))

        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.context["profile_incomplete"])
        self.assertIsNone(response.context["review_page"])

    def test_database_error_is_distinct_from_empty_results(self):
        missing_path = Path(self.temporary_directory.name) / "missing.sqlite3"
        self.client.force_login(self.teacher)

        with self.settings(REVIEW_DATABASE_PATH=missing_path):
            response = self.client.get(reverse("teacher-dashboard"))

        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.context["data_error"])
        self.assertIsNone(response.context["review_page"])

    def test_invalid_page_parameter_is_normalized(self):
        self.client.force_login(self.teacher)

        response = self.client.get(reverse("teacher-dashboard"), {"page": "not-a-number"})

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context["review_page"].page_number, 1)


class ReviewPageRenderingTests(TemporaryReviewDatabaseMixin, TestCase):
    def setUp(self):
        super().setUp()
        self.review_settings = self.settings(
            REVIEW_DATABASE_PATH=self.review_database_path,
            SUBMISSION_FILES_DIR=self.submission_files_dir,
        )
        self.review_settings.enable()
        self.addCleanup(self.review_settings.disable)

        self.student = get_user_model().objects.create_user("page_student", password="ExamplePass2026!")
        self.student.profile.school_name = "示例学校"
        self.student.profile.student_name = "张三"
        self.student.profile.save(update_fields=("school_name", "student_name"))

        self.missing_student = get_user_model().objects.create_user("page_missing_student", password="ExamplePass2026!")
        self.missing_student.profile.school_name = "示例学校"
        self.missing_student.profile.student_name = "李四"
        self.missing_student.profile.save(update_fields=("school_name", "student_name"))

        self.teacher = get_user_model().objects.create_user("page_teacher", password="ExamplePass2026!")
        self.teacher.profile.role = Profile.Role.TEACHER
        self.teacher.profile.save(update_fields=("role",))

        self.record_id = add_review(
            self.review_database_path,
            assignment_name="光学设计作业",
            learning_day_label="第 1 天",
            status="warning",
            summary="参数解释需要补充，但主要结构已经完成。",
            issues=[{"level": "warning", "message": "缺少误差分析", "location": "calculation.md"}],
        )

    def test_student_page_renders_readonly_review_fields(self):
        self.client.force_login(self.student)

        response = self.client.get(reverse("student-dashboard"))

        self.assertContains(response, "光学设计作业")
        self.assertContains(response, "第 1 天")
        self.assertContains(response, "需注意")
        self.assertContains(response, "参数解释需要补充")
        self.assertContains(response, "查看详情")

    def test_teacher_page_renders_filters_and_all_result_columns(self):
        self.client.force_login(self.teacher)

        response = self.client.get(reverse("teacher-dashboard"), {"school": "示例"})

        self.assertContains(response, 'name="school"')
        self.assertContains(response, 'name="assignment"')
        self.assertContains(response, 'name="student"')
        self.assertContains(response, 'name="status"')
        self.assertContains(response, "示例学校")
        self.assertContains(response, "张三")
        self.assertContains(response, "光学设计作业")

    def test_teacher_page_renders_completion_day_and_rankings(self):
        self.client.force_login(self.teacher)

        response = self.client.get(reverse("teacher-dashboard"))

        self.assertContains(response, "完成情况、排名与提醒")
        self.assertContains(response, "待完成名单")
        self.assertContains(response, "李四")
        self.assertContains(response, "第 1 天")
        self.assertContains(response, "总体 / 校内排名")
        self.assertContains(response, "#1")
        self.assertContains(response, "发送到学生客户端")
        self.assertContains(response, "客户端提醒")
        self.assertContains(response, "李四")
        self.assertNotContains(response, "navigator.clipboard.writeText")

    def test_teacher_can_export_real_missing_student_reminder_queue(self):
        self.client.force_login(self.teacher)

        response = self.client.get(
            reverse("teacher-reminder-export"),
            {"assignment": "optics-01"},
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response["Content-Type"], "text/csv; charset=utf-8")
        content = response.content.decode("utf-8-sig")
        self.assertIn("学校,学生姓名,作业,提醒内容,执行状态", content)
        self.assertIn("李四", content)
        self.assertIn("待发送", content)
        self.assertNotIn("张三,光学设计作业", content)

    def test_student_cannot_export_reminder_queue(self):
        self.client.force_login(self.student)

        response = self.client.get(reverse("teacher-reminder-export"))

        self.assertEqual(response.status_code, 403)

    def test_detail_page_renders_codex_review_without_write_controls_or_internal_data(self):
        self.client.force_login(self.teacher)

        response = self.client.get(reverse("submission-detail", args=(self.record_id,)))

        self.assertContains(response, "参数解释需要补充，但主要结构已经完成。")
        self.assertContains(response, "缺少误差分析")
        self.assertContains(response, "calculation.md")
        self.assertNotContains(response, "来源 IP")
        self.assertNotContains(response, "原始 JSON")
        self.assertNotContains(response, "保存评分")
        self.assertNotContains(response, "发布结果")

    def test_detail_page_renders_photo_thumbnail_link(self):
        attachment_id = add_attachment(
            self.review_database_path,
            self.record_id,
            original_name="第一题.png",
        )
        self.client.force_login(self.teacher)

        response = self.client.get(reverse("submission-detail", args=(self.record_id,)))

        photo_url = reverse("submission-attachment", args=(self.record_id, attachment_id))
        self.assertContains(response, "作业照片")
        self.assertContains(response, "第一题.png")
        self.assertContains(response, photo_url)

    def test_detail_page_supports_legacy_database_without_attachment_table(self):
        with closing(sqlite3.connect(self.review_database_path)) as conn:
            conn.execute("DROP TABLE review_attachments")
            conn.commit()
        self.client.force_login(self.teacher)

        response = self.client.get(reverse("submission-detail", args=(self.record_id,)))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "本次提交没有上传照片")


class HealthViewTests(TestCase):
    def test_health_returns_json(self):
        # 两个预检源都 mock 成健康：这条用例只验视图的组装逻辑，
        # 不应该随本机装没装 openpyxl 而变绿变红。
        # v0.12.1：views 拆成包后 health 视图在 dashboard.views.health，
        # mock 必须打在「实际使用处」，打在包名上不会生效。
        with mock.patch(
            "dashboard.views.health.migration_status",
            return_value={"state": "ok", "pending": [], "message": "已是最新。"},
        ), mock.patch(
            "dashboard.views.health.dependency_status",
            return_value={"state": "ok", "missing": [], "message": "可选依赖齐全。"},
        ):
            response = self.client.get(reverse("health"))

        # 断言语义点而不是整包全等：以前用 assertEqual(response.json(), {...})
        # 锁死了「只有两个键」，一加字段就得改测试，属于过严。
        body = response.json()
        self.assertEqual(response.status_code, 200)
        self.assertTrue(body["ok"])
        self.assertEqual(body["service"], "homework_web")
        self.assertEqual(body["migrations"]["state"], "ok")
        self.assertEqual(body["dependencies"]["state"], "ok")
        self.assertFalse(body["degraded"])

    def test_health_flags_missing_optional_dependency_as_degraded(self):
        """缺 openpyxl 时服务照样活着，但导出已经不是 Excel 了。"""
        fake = {
            "state": "missing",
            "missing": [{"module": "openpyxl", "impact": "导出会降级成 CSV"}],
            "message": "缺少可选依赖 openpyxl。",
        }
        with mock.patch("dashboard.views.health.dependency_status", return_value=fake):
            body = self.client.get(reverse("health")).json()

        self.assertTrue(body["ok"])
        self.assertTrue(body["degraded"])
        self.assertEqual(body["dependencies"]["state"], "missing")

    def test_health_flags_pending_migrations_as_degraded(self):
        """漏跑迁移时服务是活的，但功能已经退化，必须能被监控发现。"""
        fake = {
            "state": "pending",
            "pending": ["dashboard.0012_masteredissue"],
            "message": "有 1 个迁移尚未应用。",
        }
        with mock.patch("dashboard.views.health.migration_status", return_value=fake):
            body = self.client.get(reverse("health")).json()

        self.assertTrue(body["ok"])
        self.assertTrue(body["degraded"])
        self.assertEqual(body["migrations"]["state"], "pending")
        self.assertEqual(body["migrations"]["pending"], ["dashboard.0012_masteredissue"])

    def test_health_treats_unknown_migration_state_as_degraded(self):
        """探测失败不能当成健康——这是本组用例最关键的一条。"""
        fake = {"state": "unknown", "pending": [], "message": "无法读取迁移状态。"}
        with mock.patch("dashboard.views.health.migration_status", return_value=fake):
            body = self.client.get(reverse("health")).json()

        self.assertTrue(body["ok"])
        self.assertTrue(body["degraded"])
        self.assertEqual(body["migrations"]["state"], "unknown")


class DashboardAccessTests(TestCase):
    def setUp(self):
        self.student = get_user_model().objects.create_user("student", password="ExamplePass2026!")
        self.teacher = get_user_model().objects.create_user("teacher", password="ExamplePass2026!")
        self.teacher.profile.role = Profile.Role.TEACHER
        self.teacher.profile.save(update_fields=("role",))

    def test_student_can_only_open_student_dashboard(self):
        self.client.force_login(self.student)
        self.assertEqual(self.client.get(reverse("student-dashboard")).status_code, 200)
        self.assertEqual(self.client.get(reverse("teacher-dashboard")).status_code, 403)

    def test_teacher_can_only_open_teacher_dashboard(self):
        self.client.force_login(self.teacher)
        self.assertEqual(self.client.get(reverse("teacher-dashboard")).status_code, 200)
        self.assertEqual(self.client.get(reverse("student-dashboard")).status_code, 403)

    def test_anonymous_user_is_sent_to_login(self):
        response = self.client.get(reverse("student-dashboard"))

        self.assertRedirects(response, f'{reverse("login")}?next={reverse("student-dashboard")}')


class PageSmokeTests(TestCase):
    def test_login_and_registration_pages_render(self):
        self.assertContains(self.client.get(reverse("login")), "登录")
        self.assertContains(self.client.get(reverse("register")), "学生注册")

    def test_unknown_page_returns_404(self):
        self.assertEqual(self.client.get("/not-a-real-page/").status_code, 404)


class TeacherWorkflowTests(TemporaryReviewDatabaseMixin, TestCase):
    def setUp(self):
        super().setUp()
        self.review_settings = self.settings(
            REVIEW_DATABASE_PATH=self.review_database_path,
            SUBMISSION_FILES_DIR=self.submission_files_dir,
        )
        self.review_settings.enable()
        self.addCleanup(self.review_settings.disable)
        self.teacher = get_user_model().objects.create_user("workflow_teacher", password="ExamplePass2026!")
        self.teacher.profile.role = Profile.Role.TEACHER
        self.teacher.profile.save(update_fields=("role",))
        self.student = get_user_model().objects.create_user("workflow_student", password="ExamplePass2026!")
        self.student.profile.school_name = "示例学校"
        self.student.profile.student_name = "张三"
        self.student.profile.save(update_fields=("school_name", "student_name"))
        self.record_id = add_review(self.review_database_path)

    def test_teacher_pages_are_real_and_access_controlled(self):
        self.client.force_login(self.teacher)
        self.assertContains(self.client.get(reverse("teacher-assignments")), "创建作业")
        self.assertContains(self.client.get(reverse("teacher-students")), "workflow_student")
        self.assertContains(self.client.get(reverse("teacher-settings")), "关键组件")
        self.client.force_login(self.student)
        self.assertEqual(self.client.get(reverse("teacher-assignments")).status_code, 403)

    def test_teacher_can_create_versioned_assignment(self):
        self.client.force_login(self.teacher)
        response = self.client.post(reverse("teacher-assignments"), {
            "title": "光学设计作业", "school_name": "示例学校", "audience": "一班",
            "task_version": 1, "rubric_version": "v2", "instructions": "完成视频和作业",
            "status": Assignment.Status.PUBLISHED,
        })
        self.assertRedirects(response, reverse("teacher-assignments"))
        assignment = Assignment.objects.get()
        self.assertEqual(assignment.created_by, self.teacher)
        self.assertEqual(assignment.rubric_version, "v2")

    def test_teacher_feedback_requires_comment_when_returned_and_is_visible_to_student(self):
        self.client.force_login(self.teacher)
        url = reverse("submission-feedback", args=(self.record_id,))
        response = self.client.post(url, {"decision": "returned", "comment": ""}, follow=True)
        self.assertContains(response, "反馈未保存")
        self.assertFalse(TeacherFeedback.objects.exists())
        self.client.post(url, {"decision": "returned", "comment": "请补充计算过程。"})
        self.assertEqual(TeacherFeedback.objects.count(), 1)
        self.client.force_login(self.student)
        detail = self.client.get(reverse("submission-detail", args=(self.record_id,)))
        self.assertContains(detail, "退回修改")
        self.assertContains(detail, "请补充计算过程")
        self.assertNotContains(detail, "保存教师结论")

    def test_student_cannot_write_teacher_feedback(self):
        self.client.force_login(self.student)
        response = self.client.post(reverse("submission-feedback", args=(self.record_id,)), {
            "decision": "approved", "comment": "越权",
        })
        self.assertEqual(response.status_code, 403)
        self.assertFalse(TeacherFeedback.objects.exists())

    def test_teacher_sends_deduplicated_notification_to_missing_student_client(self):
        missing_user = get_user_model().objects.create_user("missing_student", password="ExamplePass2026!")
        missing_user.profile.school_name = "示例学校"
        missing_user.profile.student_name = "李四"
        missing_user.profile.save(update_fields=("school_name", "student_name"))
        self.client.force_login(self.teacher)
        response = self.client.post(
            reverse("teacher-reminder-send"),
            {"assignment": "optics-01"},
        )
        self.assertEqual(response.status_code, 302)
        notification = StudentNotification.objects.get()
        self.assertEqual(notification.target_school_name, "示例学校")
        self.assertEqual(notification.target_student_name, "李四")
        self.assertIn("光学作业", notification.message)

        self.client.post(
            reverse("teacher-reminder-send"),
            {"assignment": "optics-01"},
        )
        self.assertEqual(StudentNotification.objects.count(), 1)

    def test_teacher_can_send_custom_message_to_selected_student(self):
        selected = get_user_model().objects.create_user("selected_student", password="ExamplePass2026!")
        selected.profile.school_name = "示例学校"
        selected.profile.student_name = "李四"
        selected.profile.save(update_fields=("school_name", "student_name"))
        self.client.force_login(self.teacher)
        page = self.client.get(reverse("teacher-reminders"))
        self.assertContains(page, "提醒管理")
        self.assertContains(page, "自定义客户端提醒")
        response = self.client.post(reverse("teacher-reminder-send"), {
            "assignment": "optics-01",
            "audience": "selected",
            "students": ["示例学校|||李四"],
            "message": "明天上课前请补充作业图片。",
        })
        self.assertRedirects(response, reverse("teacher-reminders") + "?assignment=optics-01")
        notification = StudentNotification.objects.get()
        self.assertEqual(notification.target_student_name, "李四")
        self.assertEqual(notification.message, "明天上课前请补充作业图片。")


class CollaborationUploadTests(TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp_dir.cleanup)
        self.staff = get_user_model().objects.create_user("洪铭浩", password="ExamplePass2026!", is_staff=True)
        self.blocked_staff = get_user_model().objects.create_user("不在名单", password="ExamplePass2026!", is_staff=True)
        self.student = get_user_model().objects.create_user("ordinary", password="ExamplePass2026!")

    @staticmethod
    def zip_upload(name: str = "module.zip", member: str = "debug/services/codex_result_parser.py"):
        stream = io.BytesIO()
        with zipfile.ZipFile(stream, "w") as bundle:
            bundle.writestr(member, "VALUE = 1\n")
        return SimpleUploadedFile(name, stream.getvalue(), content_type="application/zip")

    def test_anonymous_is_redirected_and_non_staff_is_forbidden(self):
        url = reverse("collaboration-upload")
        self.assertRedirects(self.client.get(url), reverse("collaboration-login"))
        self.client.force_login(self.student)
        self.assertEqual(self.client.get(url).status_code, 403)

    def test_allowlisted_name_can_login_without_password(self):
        response = self.client.post(reverse("collaboration-login"), {"name": "洪铭浩"})
        self.assertRedirects(response, reverse("collaboration-upload"))
        self.assertEqual(self.client.get(reverse("collaboration-upload")).status_code, 200)

    def test_unknown_name_cannot_login(self):
        response = self.client.post(reverse("collaboration-login"), {"name": "其他人"})
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "请选择允许参与协作的姓名")

    def test_staff_outside_name_allowlist_is_forbidden(self):
        self.client.force_login(self.blocked_staff)
        self.assertEqual(self.client.get(reverse("collaboration-upload")).status_code, 403)

    @override_settings()
    def test_staff_upload_records_name_module_timestamp_and_hash(self):
        upload_dir = Path(self.temp_dir.name)
        self.client.force_login(self.staff)
        with self.settings(COLLAB_UPLOAD_DIR=upload_dir):
            response = self.client.post(reverse("collaboration-upload"), {
                "module_id": "D",
                "source_package": self.zip_upload(),
            })
        self.assertEqual(response.status_code, 302)
        metadata_files = list(upload_dir.glob("*/metadata.json"))
        self.assertEqual(len(metadata_files), 1)
        metadata = json.loads(metadata_files[0].read_text(encoding="utf-8"))
        self.assertEqual(metadata["uploader_name"], "洪铭浩")
        self.assertEqual(metadata["module_id"], "D")
        self.assertTrue(metadata["received_at"])
        package = metadata_files[0].with_name("source.zip")
        self.assertEqual(metadata["sha256"], hashlib.sha256(package.read_bytes()).hexdigest())

    def test_rejects_unsafe_or_non_zip_upload(self):
        self.client.force_login(self.staff)
        with self.settings(COLLAB_UPLOAD_DIR=Path(self.temp_dir.name)):
            unsafe = self.client.post(reverse("collaboration-upload"), {
                "module_id": "D",
                "source_package": self.zip_upload(member="../escape.py"),
            })
            text_file = self.client.post(reverse("collaboration-upload"), {
                "module_id": "D",
                "source_package": SimpleUploadedFile("source.txt", b"not zip"),
            })
        self.assertEqual(unsafe.status_code, 400)
        self.assertContains(unsafe, "不安全路径", status_code=400)
        self.assertEqual(text_file.status_code, 400)
        self.assertContains(text_file, "只允许上传 ZIP", status_code=400)
