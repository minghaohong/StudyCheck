# -*- coding: utf-8 -*-
"""Tests for the teacher assignment rule delivery chain (task 4 / assignment_delivery)."""
from __future__ import annotations

import json
import hashlib
import sqlite3
import sys
import tempfile
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import LiveServerTestCase, TestCase, override_settings
from django.core.files.uploadedfile import SimpleUploadedFile
from django.urls import reverse
from django.utils import timezone
from datetime import timedelta

from accounts.models import Profile
from dashboard.models import Assignment, AssignmentVersion, StudentGroup


def build_review_database_with_student(path: Path) -> None:
    with closing(sqlite3.connect(path)) as conn:
        conn.execute(
            """
            CREATE TABLE review_results (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                school_name TEXT NOT NULL,
                class_name TEXT NOT NULL DEFAULT '',
                student_id TEXT NOT NULL,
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
        conn.commit()


def add_student_scope(path: Path, *, school_name: str, class_name: str, student_id: str, student_name: str) -> None:
    with closing(sqlite3.connect(path)) as conn:
        conn.execute(
            """INSERT INTO review_results
               (school_name, class_name, student_id, student_name, assignment_name, assignment_key,
                learning_day_key, learning_day_label, checked_at, score, max_score, status, summary,
                issues_json, updated_at)
               VALUES (?, ?, ?, ?, '作业', 'k', 'd1', '第1天', '2026-08-20T09:00:00+08:00',
                80, 100, 'passed', '', '[]', '2026-08-20T09:01:00+08:00')""",
            (school_name, class_name, student_id, student_name),
        )
        conn.commit()


class AssignmentModelTests(TestCase):
    def setUp(self):
        self.teacher = get_user_model().objects.create_user("m_teacher", password="ExamplePass2026!")
        self.teacher.profile.role = Profile.Role.TEACHER
        self.teacher.profile.save(update_fields=("role",))

    def test_new_assignment_gets_unique_public_id_and_rule_defaults(self):
        first = Assignment.objects.create(title="A", school_name="校", created_by=self.teacher)
        second = Assignment.objects.create(title="B", school_name="校", created_by=self.teacher)

        self.assertTrue(first.assignment_id.startswith("A-"))
        self.assertNotEqual(first.assignment_id, second.assignment_id)
        self.assertEqual(first.required_videos, [])
        self.assertEqual(first.min_learning_seconds, 0)
        self.assertEqual(first.fields_schema, {})
        self.assertEqual(first.rubric, {})
        self.assertEqual(first.priority, Assignment.Priority.NORMAL)

    def test_publish_writes_snapshot_and_modify_published_bumps_version(self):
        assignment = Assignment.objects.create(
            title="光学", school_name="示例学校", audience="一班", status=Assignment.Status.DRAFT,
            created_by=self.teacher,
        )
        self.assertEqual(AssignmentVersion.objects.count(), 0)

        # First publish keeps task_version=1 and writes the v1 snapshot.
        self.client.force_login(self.teacher)
        self.client.post(reverse("teacher-assignment-publish", args=(assignment.pk,)))
        assignment.refresh_from_db()
        self.assertEqual(assignment.status, Assignment.Status.PUBLISHED)
        self.assertEqual(assignment.task_version, 1)
        self.assertEqual(AssignmentVersion.objects.count(), 1)

        # Editing an already-published assignment bumps to v2 and snapshots again.
        self.client.post(
            reverse("teacher-assignment-update", args=(assignment.pk,)),
            {
                "title": "光学", "school_name": "示例学校", "audience": "一班",
                "task_version": 1, "rubric_version": "v2", "instructions": "新的要求",
                "opens_at": "", "deadline_at": "", "status": "published",
            },
        )
        assignment.refresh_from_db()
        self.assertEqual(assignment.task_version, 2)
        versions = AssignmentVersion.objects.filter(assignment=assignment).order_by("task_version")
        self.assertEqual(list(versions.values_list("task_version", flat=True)), [1, 2])
        self.assertEqual(versions.get(task_version=1).snapshot["instructions"], "")


class AssignmentApiVisibilityTests(TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.review_db = Path(self.tmp.name) / "review_results.db"
        build_review_database_with_student(self.review_db)
        add_student_scope(self.review_db, school_name="示例学校", class_name="一班", student_id="S-001", student_name="张三")
        add_student_scope(self.review_db, school_name="示例学校", class_name="二班", student_id="S-002", student_name="李四")
        add_student_scope(self.review_db, school_name="外地学校", class_name="一班", student_id="S-009", student_name="王五")

        self.settings = self.settings(REVIEW_DATABASE_PATH=self.review_db)
        self.settings.enable()
        self.addCleanup(self.settings.disable)

        self.teacher = get_user_model().objects.create_user("api_teacher", password="ExamplePass2026!")
        self.teacher.profile.role = Profile.Role.TEACHER
        self.teacher.profile.save(update_fields=("role",))

    def _make(self, **kwargs):
        defaults = dict(title="光学作业", school_name="示例学校", audience="一班",
                        status=Assignment.Status.PUBLISHED, created_by=self.teacher)
        defaults.update(kwargs)
        return Assignment.objects.create(**defaults)

    def test_draft_hidden_published_visible_in_scope(self):
        draft = self._make(status=Assignment.Status.DRAFT, title="草稿")
        self._make(title="正式作业", required_videos=["v1"], min_learning_seconds=600)

        resp = self.client.get(reverse("api-assignment-list"), {"student_id": "S-001"})
        self.assertEqual(resp.status_code, 200)
        titles = [item["title"] for item in resp.json()["assignments"]]
        self.assertIn("正式作业", titles)
        self.assertNotIn("草稿", titles)
        self.assertNotIn(str(draft.assignment_id), [a["assignment_id"] for a in resp.json()["assignments"]])

    def test_inline_markdown_without_filename_gets_client_safe_name(self):
        """回归 sc-20261022-011：行内发布的作业没有文件名时，客户端会拒绝导入。

        学生端 learning/assignment_delivery.py 的要求：文件名非空、不含路径分隔符
        和 Windows 非法字符、扩展名是 .md/.markdown；后端必须按这个契约下发，
        否则界面报「教师端下发的 Markdown 文件名不安全」，云端作业原文导入不了。
        """
        assignment = self._make(
            title="行内作业", source_filename="", source_sha256="",
            source_markdown="# 行内作业\n请写一段说明。",
        )
        response = self.client.get(
            reverse("api-assignment-detail", args=(assignment.assignment_id,)), {"student_id": "S-001"}
        )
        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertEqual(body["source_filename"], f"{assignment.assignment_id}.md")
        self.assertEqual(
            body["source_sha256"], hashlib.sha256(body["source_markdown"].encode("utf-8")).hexdigest()
        )

    def test_unsafe_markdown_filename_is_sanitised_for_client(self):
        assignment = self._make(title="脏文件名", source_filename="a:b?c.md", source_markdown="# 正文")
        body = self.client.get(
            reverse("api-assignment-detail", args=(assignment.assignment_id,)), {"student_id": "S-001"}
        ).json()
        self.assertEqual(body["source_filename"], "abc.md")

    def test_assignment_without_markdown_keeps_empty_filename(self):
        assignment = self._make(title="无原文")
        body = self.client.get(reverse("api-assignment-list"), {"student_id": "S-001", "school_name": "示例学校"}).json()
        item = next(entry for entry in body["assignments"] if entry["assignment_id"] == assignment.assignment_id)
        self.assertEqual(item["source_filename"], "")

    def test_published_markdown_is_delivered_to_scoped_student(self):
        assignment = self._make(
            title="云端课程", source_filename="cloud-task.md",
            source_markdown="# 云端课程\n请完成图片指定任务。", source_sha256="a" * 64,
        )
        response = self.client.get(reverse("api-assignment-detail", args=(assignment.assignment_id,)), {"student_id": "S-001"})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["source_filename"], "cloud-task.md")
        self.assertIn("完成图片指定任务", response.json()["source_markdown"])

    def test_priority_is_delivered_and_orders_student_list(self):
        self._make(title="普通任务", priority=Assignment.Priority.NORMAL)
        self._make(title="紧急任务", priority=Assignment.Priority.URGENT)
        response = self.client.get(reverse("api-assignment-list"), {"student_id": "S-001"})
        items = response.json()["assignments"]
        self.assertEqual([item["title"] for item in items], ["紧急任务", "普通任务"])
        self.assertEqual(items[0]["priority"], 100)
        self.assertEqual(items[0]["priority_label"], "紧急")

    def test_audience_and_school_scoping(self):
        self._make(title="一班作业", audience="一班")
        resp1 = self.client.get(reverse("api-assignment-list"), {"student_id": "S-001"})
        self.assertEqual(len(resp1.json()["assignments"]), 1)
        # S-002 is in 二班, audience=一班 -> not visible.
        resp2 = self.client.get(reverse("api-assignment-list"), {"student_id": "S-002"})
        self.assertEqual(resp2.json()["assignments"], [])
        # S-009 is a different school entirely.
        resp9 = self.client.get(reverse("api-assignment-list"), {"student_id": "S-009"})
        self.assertEqual(resp9.json()["assignments"], [])

    def test_multi_group_assignment_is_visible_only_to_members(self):
        first_user = get_user_model().objects.create_user("student_one")
        first = first_user.profile
        first.role, first.school_name, first.student_name = Profile.Role.STUDENT, "示例学校", "S-001"
        first.save()
        second_user = get_user_model().objects.create_user("student_two")
        second = second_user.profile
        second.role, second.school_name, second.student_name = Profile.Role.STUDENT, "示例学校", "S-002"
        second.save()
        group = StudentGroup.objects.create(name="竞赛组", school_name="示例学校", created_by=self.teacher)
        group.members.add(first)
        assignment = self._make(title="竞赛组作业", audience="")
        assignment.target_groups.add(group)

        visible = self.client.get(reverse("api-assignment-list"), {"student_id": "S-001", "school_name": "示例学校"})
        hidden = self.client.get(reverse("api-assignment-list"), {"student_id": "S-002", "school_name": "示例学校"})
        self.assertEqual([item["title"] for item in visible.json()["assignments"]], ["竞赛组作业"])
        self.assertEqual(visible.json()["assignments"][0]["groups"][0]["name"], "竞赛组")
        self.assertEqual(hidden.json()["assignments"], [])

    def test_explicit_scope_with_profile_returns_list_not_500(self):
        """回归 sc-20261022-010：按组布置作业 + 学生档案存在时必须 200，不能 500。

        旧实现把 `_assignment_visible_to_student` 里的局部变量命名为 `audience`，
        遮蔽了模块级 `audience` 服务，显式范围分支一执行就 UnboundLocalError，
        线上表现为学生端拉取作业 500、界面提示「云端暂不可用」。
        """
        user = get_user_model().objects.create_user("student_scoped")
        profile = user.profile
        profile.role, profile.school_name, profile.student_name = Profile.Role.STUDENT, "示例学校", "S-001"
        profile.save()
        group = StudentGroup.objects.create(name="回归组", school_name="示例学校", created_by=self.teacher)
        group.members.add(profile)
        assignment = self._make(title="按组发布作业", audience="")
        assignment.target_groups.add(group)

        resp = self.client.get(reverse("api-assignment-list"), {"student_id": "S-001", "school_name": "示例学校"})
        self.assertEqual(resp.status_code, 200)
        self.assertEqual([item["title"] for item in resp.json()["assignments"]], ["按组发布作业"])
        detail = self.client.get(
            reverse("api-assignment-detail", args=(assignment.assignment_id,)),
            {"student_id": "S-001", "school_name": "示例学校"},
        )
        self.assertEqual(detail.status_code, 200)
        self.assertEqual(detail.json()["title"], "按组发布作业")

    def test_closed_assignment_not_listed_but_history_snapshot_still_readable(self):
        assignment = self._make(title="将关闭", audience="一班")
        from dashboard.views import _ensure_assignment_snapshot

        _ensure_assignment_snapshot(assignment, created_by=self.teacher)
        self.client.force_login(self.teacher)
        self.client.post(reverse("teacher-assignment-close", args=(assignment.pk,)))

        listing = self.client.get(reverse("api-assignment-list"), {"student_id": "S-001"})
        self.assertEqual(listing.json()["assignments"], [])
        detail = self.client.get(reverse("api-assignment-detail", args=(assignment.assignment_id,)), {"student_id": "S-001"})
        self.assertEqual(detail.status_code, 404)
        # Historical version snapshot remains queryable for old submissions.
        version = self.client.get(
            reverse("api-assignment-version", args=(assignment.assignment_id, 1)), {"student_id": "S-001"}
        )
        self.assertEqual(version.status_code, 200)
        self.assertEqual(version.json()["assignment_id"], assignment.assignment_id)

    def test_unknown_assignment_id_returns_readable_404_not_500(self):
        resp = self.client.get(reverse("api-assignment-detail", args=("A-does-not-exist",)), {"student_id": "S-001"})
        self.assertEqual(resp.status_code, 404)
        body = resp.json()
        self.assertIn("error", body)
        self.assertIn("code", body["error"])

    def test_missing_student_id_is_400(self):
        resp = self.client.get(reverse("api-assignment-list"))
        self.assertEqual(resp.status_code, 400)
        self.assertIn("error", resp.json())


class AssignmentPermissionTests(TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.review_db = Path(self.tmp.name) / "review_results.db"
        build_review_database_with_student(self.review_db)
        s = self.settings(REVIEW_DATABASE_PATH=self.review_db)
        s.enable()
        self.addCleanup(s.disable)
        self.teacher = get_user_model().objects.create_user("p_teacher", password="ExamplePass2026!")
        self.teacher.profile.role = Profile.Role.TEACHER
        self.teacher.profile.save(update_fields=("role",))
        self.student = get_user_model().objects.create_user("p_student", password="ExamplePass2026!")
        self.student.profile.role = Profile.Role.STUDENT
        self.student.profile.save(update_fields=("role",))
        self.assignment = Assignment.objects.create(title="x", school_name="校", created_by=self.teacher)

    def test_student_cannot_publish_or_close(self):
        self.client.force_login(self.student)
        self.assertEqual(self.client.post(reverse("teacher-assignment-publish", args=(self.assignment.pk,))).status_code, 403)
        self.assertEqual(self.client.post(reverse("teacher-assignment-close", args=(self.assignment.pk,))).status_code, 403)
        self.assignment.refresh_from_db()
        self.assertEqual(self.assignment.status, Assignment.Status.DRAFT)

    def test_teacher_post_publish_changes_db_state(self):
        self.client.force_login(self.teacher)
        self.client.post(reverse("teacher-assignment-publish", args=(self.assignment.pk,)))
        self.assignment.refresh_from_db()
        self.assertEqual(self.assignment.status, Assignment.Status.PUBLISHED)
        self.assertTrue(AssignmentVersion.objects.filter(assignment=self.assignment).exists())

    def test_student_cannot_upload_assignment_markdown(self):
        self.client.force_login(self.student)
        response = self.client.post(
            reverse("teacher-assignments"),
            {"title": "越权", "school_name": "校", "task_version": 1, "rubric_version": "v1", "status": "draft",
             "source_markdown": SimpleUploadedFile("task.md", b"# should not save", content_type="text/markdown")},
        )
        self.assertEqual(response.status_code, 403)
        self.assertFalse(Assignment.objects.filter(title="越权").exists())


class AssignmentMarkdownPublishingTests(TestCase):
    def setUp(self):
        self.teacher = get_user_model().objects.create_user("md_teacher", password="ExamplePass2026!")
        self.teacher.profile.role = Profile.Role.TEACHER
        self.teacher.profile.save(update_fields=("role",))
        self.client.force_login(self.teacher)

    def _post(self, upload):
        return self.client.post(reverse("teacher-assignments"), {
            "title": "提示词练习", "school_name": "示例学校", "audience": "一班",
            "task_version": 1, "rubric_version": "v1", "instructions": "按要求完成",
            "opens_at": "", "deadline_at": "", "status": "published", "source_markdown": upload,
        })

    def test_utf8_markdown_is_versioned_and_delivered_by_api(self):
        response = self._post(SimpleUploadedFile("lesson.md", "# 今日任务\n完成指定练习。".encode(), content_type="text/markdown"))
        self.assertEqual(response.status_code, 302)
        assignment = Assignment.objects.get(title="提示词练习")
        self.assertEqual(assignment.source_filename, "lesson.md")
        self.assertEqual(len(assignment.source_sha256), 64)
        snapshot = AssignmentVersion.objects.get(assignment=assignment, task_version=1).snapshot
        self.assertIn("# 今日任务", snapshot["source_markdown"])

    def test_v10_large_course_book_teacher_upload(self):
        source = Path(r"D:\微信\xwechat_files\wxid_goxd63pe66mv32_3c00\msg\file\2026-10\Codex课程完整实施手册_V10_4周64小时_2026-10-23(1).md")
        if not source.exists():
            self.skipTest("V10 handoff document is not available")
        payload = source.read_bytes()
        response = self._post(SimpleUploadedFile("Codex课程完整实施手册_V10.md", payload, content_type="text/markdown"))
        self.assertEqual(response.status_code, 302)
        assignment = Assignment.objects.get(title="提示词练习")
        self.assertEqual(assignment.source_markdown.encode("utf-8"), payload)
        self.assertEqual(len(assignment.source_sha256), 64)

    def test_rejects_non_markdown_empty_and_non_utf8_uploads(self):
        for name, body in (("task.txt", b"hello"), ("task.md", b""), ("task.md", b"\xff\xfe\xfa")):
            response = self._post(SimpleUploadedFile(name, body))
            self.assertEqual(response.status_code, 200)
        self.assertEqual(Assignment.objects.count(), 0)

    def test_teacher_page_renders_human_readable_deadline_reminder(self):
        Assignment.objects.create(
            title="今晚截止", school_name="示例学校", created_by=self.teacher,
            status=Assignment.Status.PUBLISHED, deadline_at=timezone.now() + timedelta(hours=2),
        )
        response = self.client.get(reverse("teacher-assignments"))
        self.assertContains(response, "今日提醒")
        self.assertContains(response, "今晚截止")
        self.assertContains(response, "将在今天")
        self.assertNotContains(response, '"success"')


class AssignmentDeadlineTests(AssignmentApiVisibilityTests):
    def test_future_and_expired_assignments_are_hidden(self):
        self._make(title="未开放", opens_at=timezone.now() + timedelta(hours=1))
        self._make(title="已截止", deadline_at=timezone.now() - timedelta(seconds=1))
        self._make(title="进行中", deadline_at=timezone.now() + timedelta(hours=1))
        response = self.client.get(reverse("api-assignment-list"), {"student_id": "S-001"})
        self.assertEqual([item["title"] for item in response.json()["assignments"]], ["进行中"])


# ---------------------------------------------------------------------------
# Real local HTTP integration: the desktop AssignmentClient talks to a real
# Django LiveServer over loopback, including on-disk versioned caching.
# ---------------------------------------------------------------------------
from project_layout import client_source_dir

DEBUG_DIR = client_source_dir()
if str(DEBUG_DIR) not in sys.path:
    sys.path.insert(0, str(DEBUG_DIR))


class AssignmentClientLiveServerTests(LiveServerTestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.review_db = Path(self.tmp.name) / "review_results.db"
        build_review_database_with_student(self.review_db)
        add_student_scope(self.review_db, school_name="示例学校", class_name="一班", student_id="S-001", student_name="张三")
        override = override_settings(REVIEW_DATABASE_PATH=self.review_db)
        override.enable()
        self.addCleanup(override.disable)

        self.teacher = get_user_model().objects.create_user("live_teacher", password="ExamplePass2026!")
        self.teacher.profile.role = Profile.Role.TEACHER
        self.teacher.profile.save(update_fields=("role",))
        self.assignment = Assignment.objects.create(
            title="光学设计", school_name="示例学校", audience="一班",
            status=Assignment.Status.PUBLISHED, required_videos=["v1", "v2"],
            min_learning_seconds=900, task_version=1, rubric_version="v1",
            instructions="看视频并完成作业", created_by=self.teacher,
        )
        from dashboard.views import _ensure_assignment_snapshot

        _ensure_assignment_snapshot(self.assignment, created_by=self.teacher)

    def test_client_reads_live_rules_and_caches_version_offline(self):
        from learning.assignment_client import AssignmentCacheMissing, AssignmentClient

        cache_path = Path(self.tmp.name) / "cache.json"
        client = AssignmentClient(self.live_server_url, "S-001", cache_path=cache_path)

        payload = client.refresh_cache()
        self.assertEqual(len(payload["assignments"]), 1)
        rule = payload["assignments"][0]
        self.assertEqual(rule["task_version"], 1)
        self.assertEqual(rule["rubric_version"], "v1")
        self.assertEqual(rule["required_videos"], ["v1", "v2"])
        self.assertEqual(rule["min_learning_seconds"], 900)

        # Cache file carries the version.
        cached = client.read_cache()
        self.assertEqual(cached["task_version"], 1)
        self.assertEqual(cached["rubric_version"], "v1")
        self.assertTrue(cached["fetched_at"])

        # Editing the server rule bumps the version; the client re-reads v2 and the
        # old v1 snapshot remains fetchable by direct version URL.
        self.assignment.instructions = "更新后的要求"
        self.assignment.task_version = 2
        self.assignment.save()
        from dashboard.views import _ensure_assignment_snapshot

        _ensure_assignment_snapshot(self.assignment, created_by=self.teacher)
        client2 = AssignmentClient(self.live_server_url, "S-001", cache_path=cache_path)
        again = client2.refresh_cache()
        self.assertEqual(again["assignments"][0]["task_version"], 2)
        old = client2.fetch_version(self.assignment.assignment_id, 1)
        self.assertEqual(old["instructions"], "看视频并完成作业")

    def test_teacher_publish_reaches_student_homepage_with_start_path(self):
        from storage import path_context
        from workflows import assignment_sync
        from web_desktop import actions, state

        markdown = "# 光学设计\n\n- 观看视频：https://www.bilibili.com/video/BV1sqNb6TEss/\n"
        self.assignment.source_markdown = markdown
        self.assignment.source_filename = "光学设计.md"
        self.assignment.source_sha256 = hashlib.sha256(markdown.encode("utf-8")).hexdigest()
        self.assignment.save(update_fields=["source_markdown", "source_filename", "source_sha256"])
        from dashboard.views import _ensure_assignment_snapshot
        _ensure_assignment_snapshot(self.assignment, created_by=self.teacher)

        root = Path(self.tmp.name)
        cache_path = root / "student_data" / "assignment_rules_cache.json"
        ui_path = root / "student_config" / "ui_state.json"
        ui_path.parent.mkdir(parents=True, exist_ok=True)
        ui_path.write_text(json.dumps({"student_name": "S-001", "school_name": "示例学校"}, ensure_ascii=False), encoding="utf-8")
        with patch.object(assignment_sync, "default_base_url", return_value=self.live_server_url), \
             patch.object(assignment_sync, "default_cache_path", return_value=cache_path), \
             patch.object(path_context, "IMPORTS_DIR", root / "imports"), \
             patch.object(path_context, "UI_STATE_PATH", ui_path), \
             patch.object(path_context, "DATA_DIR", root / "student_data"):
            result = actions.sync_teacher_assignments()
            self.assertTrue(result["ok"], result.get("error"))
            self.assertEqual(result["source"], "live")
            self.assertEqual(len(result["assignments"]), 1)
            homepage = state.snapshot()["assignments"]
            self.assertEqual(len(homepage), 1)
            self.assertEqual(homepage[0]["title"], "光学设计")
            self.assertEqual(Path(homepage[0]["local_path"]).read_text(encoding="utf-8"), markdown)


class CloudProfileScopeFallbackTests(TestCase):
    """091：新身份只有云端档案时，同校已发布作业能下发（scope 兜底）。

    以前 _resolve_student_scope 只认 Django Profile 与 review_results，
    新身份两者皆无恒返回空列表。兜底只做加法：同名同校才认，错校/查无
    此人仍为空，老路径优先级不变。
    """

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.review_db = Path(self.tmp.name) / "review_results.db"
        build_review_database_with_student(self.review_db)
        with closing(sqlite3.connect(self.review_db)) as conn:
            conn.execute(
                """
                CREATE TABLE student_cloud_profiles (
                    identity_key TEXT PRIMARY KEY,
                    student_name TEXT NOT NULL,
                    school_name TEXT NOT NULL,
                    recovery_code_hash TEXT NOT NULL DEFAULT '',
                    snapshot_json TEXT NOT NULL DEFAULT '{}',
                    created_at TEXT NOT NULL DEFAULT '',
                    updated_at TEXT NOT NULL DEFAULT ''
                )
                """
            )
            conn.executemany(
                "INSERT INTO student_cloud_profiles (identity_key, student_name, school_name) VALUES (?, ?, ?)",
                [
                    ("k-new", "新同学", "示例学校"),
                    ("k-dup-a", "重名同学", "示例学校"),
                    ("k-dup-b", "重名同学", "外地学校"),
                ],
            )
            conn.commit()
        s = self.settings(REVIEW_DATABASE_PATH=self.review_db)
        s.enable()
        self.addCleanup(s.disable)
        self.teacher = get_user_model().objects.create_user("cloud_teacher", password="ExamplePass2026!")
        self.teacher.profile.role = Profile.Role.TEACHER
        self.teacher.profile.save(update_fields=("role",))
        Assignment.objects.create(
            title="同校已发布", school_name="示例学校", audience="",
            status=Assignment.Status.PUBLISHED, created_by=self.teacher,
        )
        Assignment.objects.create(
            title="外校已发布", school_name="外地学校", audience="",
            status=Assignment.Status.PUBLISHED, created_by=self.teacher,
        )

    def _titles(self, params):
        resp = self.client.get(reverse("api-assignment-list"), params)
        self.assertEqual(resp.status_code, 200)
        return [item["title"] for item in resp.json()["assignments"]]

    def test_new_cloud_identity_gets_same_school_published(self):
        self.assertEqual(
            self._titles({"student_id": "新同学", "school_name": "示例学校"}),
            ["同校已发布"],
        )

    def test_cloud_identity_wrong_school_gets_nothing(self):
        self.assertEqual(
            self._titles({"student_id": "新同学", "school_name": "外地学校"}),
            [],
        )

    def test_unknown_student_still_gets_nothing(self):
        self.assertEqual(
            self._titles({"student_id": "查无此人", "school_name": "示例学校"}),
            [],
        )

    def test_cloud_identity_without_school_unique_match(self):
        self.assertEqual(self._titles({"student_id": "新同学"}), ["同校已发布"])

    def test_cloud_identity_without_school_ambiguous_match_gets_nothing(self):
        # 同名两校且请求没带学校：不猜，仍为空；带学校则按同校下发。
        self.assertEqual(self._titles({"student_id": "重名同学"}), [])
        self.assertEqual(
            self._titles({"student_id": "重名同学", "school_name": "示例学校"}),
            ["同校已发布"],
        )
