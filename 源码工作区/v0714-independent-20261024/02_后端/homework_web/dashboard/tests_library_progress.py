# -*- coding: utf-8 -*-
"""教师端按作业分模块进度（申领进度）+ 菜单五组测试（2026-12-13 新增）。

覆盖：分桶（已完成/进行中/未开始/未到开始/进度暂不可用）、逾期正交
标记、（姓名，学校）去重取最新、withdrawn/abandoned 单列、待确认
claim（assignment 为空）、manifest 缺失传 {} 标注基线暂缺、旧包靠
video_key/video_id 匹配 + 首次提交 MIN(received_at)、验证题/可选集
剔除集数分母、exclusions 过滤、权限（教师/管理员/只读教师可读、
学生 403、未登录跳登录）、空申领、列表批量加载不逐人查库、
导航五组入口不丢失。

抽查型场景（构造数据、合成姓名）：257/276 型（已逾期但实际做到
257 集，分桶进行中 + 逾期标记）和 119/121 型（必做 121 集做到
119 集，验证/可选集不进分母，不误判已完成/未交）。

学生姓名/学校一律用合成值；评审库与谱系清单都用临时文件。
"""
import hashlib
import json
import sqlite3
import tempfile
from contextlib import closing
from datetime import timedelta
from pathlib import Path

from django.contrib.auth import get_user_model
from django.db import connection
from django.test import TestCase
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from accounts.models import Profile
from dashboard.library_progress import (
    build_library_item_progress,
    build_library_progress,
    required_episodes,
)
from dashboard.models import Assignment, ClaimRecord, LibraryItem, MarkdownLibraryItem

SCHOOL = "测试学校"


def _url(index):
    return "https://www.bilibili.com/video/BV%010d?p=1" % index


def _vid(url):
    return hashlib.sha1(url.encode("utf-8")).hexdigest()[:10]


def _md(episodes):
    """episodes: [(标题, url), ...] -> single_card 形态 MD。"""
    lines = ["# 测试课", ""]
    for number, (title, url) in enumerate(episodes, start=1):
        lines.append("- P%03d %s｜00:10:00｜%s" % (number, title, url))
    return "\n".join(lines) + "\n"


def _normal_episodes(count, start=1):
    return [("第%d集" % i, _url(i)) for i in range(start, start + count)]


class LibraryProgressBase(TestCase):
    def setUp(self):
        user_model = get_user_model()
        self.teacher = user_model.objects.create_user("lp_teacher", password="x")
        self.teacher.profile.role = Profile.Role.TEACHER
        self.teacher.profile.save(update_fields=("role",))
        self.readonly = user_model.objects.create_user("lp_readonly", password="x")
        self.readonly.profile.role = Profile.Role.READONLY_TEACHER
        self.readonly.profile.save(update_fields=("role",))
        self.admin = user_model.objects.create_user("lp_admin", password="x")
        self.admin.profile.role = Profile.Role.ADMIN
        self.admin.profile.save(update_fields=("role",))
        self.student_user = user_model.objects.create_user("lp_student", password="x")
        self.student_user.profile.role = Profile.Role.STUDENT
        self.student_user.profile.school_name = SCHOOL
        self.student_user.profile.student_name = "测试学生甲"
        self.student_user.profile.save()

        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.review_db = Path(self.tmp.name) / "review_results.sqlite3"
        self._make_review_db()
        self.manifest_path = Path(self.tmp.name) / "personal_episode_lineage.json"
        self._write_manifest([])
        overrides = self.settings(
            REVIEW_DATABASE_PATH=self.review_db,
            PERSONAL_LINEAGE_MANIFEST_PATH=self.manifest_path,
        )
        overrides.enable()
        self.addCleanup(overrides.disable)
        self._seq = 0
        self.now = timezone.now()

    def _make_review_db(self):
        with closing(sqlite3.connect(self.review_db)) as conn:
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
                    updated_at TEXT NOT NULL,
                    extra_json TEXT,
                    upload_id TEXT,
                    created_at TEXT,
                    submission_id TEXT,
                    receipt_no TEXT
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE student_cloud_profiles (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    student_name TEXT NOT NULL,
                    school_name TEXT NOT NULL,
                    snapshot_json TEXT NOT NULL
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE submissions (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    school_name TEXT,
                    student_name TEXT,
                    assignment_key TEXT,
                    received_at TEXT,
                    review_result_id INTEGER
                )
                """
            )
            conn.commit()

    def _write_manifest(self, students):
        self.manifest_path.write_text(
            json.dumps({"schema": 1, "students": students}, ensure_ascii=False),
            encoding="utf-8",
        )

    def make_item(self, episodes, title="测试课", episode_count=0):
        self._seq += 1
        md = MarkdownLibraryItem.objects.create(
            title=title,
            source_filename="lp-%d.md" % self._seq,
            source_sha256=("%064d" % self._seq),
            source_markdown=_md(episodes),
            validation={"ok": True, "cards": len(episodes), "format": "single_card"},
            status=MarkdownLibraryItem.Status.APPROVED,
            created_by=self.teacher,
        )
        return LibraryItem.objects.create(
            library_item_id="LIB-20261213-%03d" % self._seq,
            source_md=md,
            title=title,
            course_key="lp-course-%d" % self._seq,
            episode_count=episode_count,
            default_days=14,
            status=LibraryItem.Status.LISTED,
            published_by=self.teacher,
            published_at=self.now,
        )

    def make_claim(self, item, name, school=SCHOOL,
                   status=ClaimRecord.Status.ACTIVE,
                   start_offset_days=-7, deadline_offset_days=7,
                   with_assignment=True, claimed_offset_days=None):
        self._seq += 1
        assignment = None
        if with_assignment:
            assignment = Assignment.objects.create(
                title=item.title,
                school_name=school,
                status=Assignment.Status.PUBLISHED,
                created_by=self.teacher,
                deadline_at=self.now + timedelta(days=deadline_offset_days),
            )
        claim = ClaimRecord.objects.create(
            claim_id="CLM-20261213-%04d" % self._seq,
            student_id=name,
            school_name=school,
            library_item=item,
            assignment=assignment,
            status=status,
            start_at=self.now + timedelta(days=start_offset_days),
            deadline_at=self.now + timedelta(days=deadline_offset_days),
        )
        if claimed_offset_days is not None:
            ClaimRecord.objects.filter(pk=claim.pk).update(
                claimed_at=self.now + timedelta(days=claimed_offset_days),
            )
            claim.refresh_from_db()
        return claim

    def add_watched(self, name, urls, school=SCHOOL, homework_status="not_started"):
        items = {}
        for url in urls:
            items[_vid(url)] = {
                "url": url,
                "id": _vid(url),
                "completed": True,
                "watch_summary": {
                    "effective_watch_ratio": 0.95,
                    "max_position_ratio": 0.98,
                    "duration_seconds": 600,
                },
                "homework_status": homework_status,
            }
        snapshot = {"progress": {"courses": {"c1": {"items": items}}}}
        with closing(sqlite3.connect(self.review_db)) as conn:
            conn.execute(
                "INSERT INTO student_cloud_profiles "
                "(student_name, school_name, snapshot_json) VALUES (?, ?, ?)",
                (name, school, json.dumps(snapshot, ensure_ascii=False)),
            )
            conn.commit()

    def add_review(self, name, extra=None, school=SCHOOL,
                   assignment_key="old-pack-1", assignment_name="旧包作业"):
        with closing(sqlite3.connect(self.review_db)) as conn:
            cursor = conn.execute(
                """
                INSERT INTO review_results (
                    school_name, student_name, assignment_name, assignment_key,
                    learning_day_key, learning_day_label, checked_at, score,
                    max_score, status, summary, issues_json, updated_at, extra_json
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    school, name, assignment_name, assignment_key,
                    "day-1", "第 1 天", "2026-12-01T09:00:00+08:00", 86, 100,
                    "passed", "完成较好。", "[]", "2026-12-01T09:01:00+08:00",
                    json.dumps(extra or {}, ensure_ascii=False),
                ),
            )
            conn.commit()
            return cursor.lastrowid

    def add_submission(self, name, assignment_key, received_at,
                       school=SCHOOL, review_result_id=None):
        with closing(sqlite3.connect(self.review_db)) as conn:
            conn.execute(
                "INSERT INTO submissions "
                "(school_name, student_name, assignment_key, received_at, "
                "review_result_id) VALUES (?, ?, ?, ?, ?)",
                (school, name, assignment_key, received_at, review_result_id),
            )
            conn.commit()

    def row_for(self, item):
        return build_library_item_progress(item, now=self.now)["row"]

    def student_row(self, item, name):
        for row in self.row_for(item)["students"]:
            if row["name"] == name:
                return row
        self.fail("student row not found: %s" % name)


class BucketAndSummaryTests(LibraryProgressBase):
    def test_buckets_completion_average_overdue(self):
        item = self.make_item(_normal_episodes(4), title="分桶课")
        urls = [_url(i) for i in range(1, 5)]
        self.make_claim(item, "测试学生甲")
        self.add_watched("测试学生甲", urls)
        self.make_claim(item, "测试学生乙")
        self.add_watched("测试学生乙", urls[:2])
        self.make_claim(item, "测试学生丙")
        self.make_claim(item, "测试学生丁", start_offset_days=3,
                        deadline_offset_days=17)
        self.make_claim(item, "测试学生戊", deadline_offset_days=-1)
        self.add_watched("测试学生戊", urls[:1])

        row = self.row_for(item)
        self.assertEqual(row["total_episodes"], 4)
        self.assertEqual(row["claimed_count"], 5)
        self.assertEqual(row["completed_count"], 1)
        self.assertEqual(row["in_progress_count"], 2)
        self.assertEqual(row["not_started_count"], 1)
        self.assertEqual(row["not_yet_started_count"], 1)
        self.assertEqual(row["unavailable_count"], 0)
        self.assertEqual(row["overdue_count"], 1)
        self.assertEqual(row["completion_rate"], 20.0)
        self.assertEqual(row["average_percent"], 35.0)

        overdue = self.student_row(item, "测试学生戊")
        self.assertEqual(overdue["bucket"], "in_progress")
        self.assertTrue(overdue["is_overdue"])
        self.assertEqual(self.student_row(item, "测试学生丁")["bucket"],
                         "not_yet_started")
        self.assertEqual(self.student_row(item, "测试学生丙")["bucket"],
                         "not_started")

    def test_completed_by_status_even_without_evidence(self):
        item = self.make_item(_normal_episodes(4))
        self.make_claim(item, "测试学生甲",
                        status=ClaimRecord.Status.COMPLETED)
        row = self.student_row(item, "测试学生甲")
        self.assertEqual(row["bucket"], "completed")
        self.assertFalse(row["is_overdue"])

    def test_list_and_detail_pages_render(self):
        item = self.make_item(_normal_episodes(2), title="页面课")
        self.make_claim(item, "测试学生甲")
        self.add_watched("测试学生甲", [_url(1)])
        self.client.force_login(self.teacher)
        response = self.client.get(reverse("teacher-library-progress"))
        self.assertEqual(response.status_code, 200)
        html = response.content.decode("utf-8")
        self.assertIn("页面课", html)
        self.assertIn("申领进度", html)
        detail_url = reverse(
            "teacher-library-progress-detail",
            kwargs={"library_item_id": item.library_item_id},
        )
        response = self.client.get(detail_url)
        self.assertEqual(response.status_code, 200)
        html = response.content.decode("utf-8")
        self.assertIn("测试学生甲", html)
        self.assertIn("1/2", html)
        self.assertIn("看完 1", html)
        self.assertIn(reverse("teacher-card-progress"), html)
        self.assertIn("逐卡明细", html)

    def test_detail_pk_fallback_and_404(self):
        item = self.make_item(_normal_episodes(1))
        self.client.force_login(self.teacher)
        response = self.client.get(
            "/teacher/library/progress/%d/" % item.pk,
        )
        self.assertEqual(response.status_code, 200)
        response = self.client.get("/teacher/library/progress/LIB-NOPE-404/")
        self.assertEqual(response.status_code, 404)


class DedupeAndSeparateTests(LibraryProgressBase):
    def test_dedupe_latest_and_withdrawn_abandoned_separate(self):
        item = self.make_item(_normal_episodes(2))
        # 甲：旧退回 + 新申领 -> 只进分母，退回历史不重复单列。
        self.make_claim(item, "测试学生甲",
                        status=ClaimRecord.Status.WITHDRAWN,
                        claimed_offset_days=-10)
        self.make_claim(item, "测试学生甲", claimed_offset_days=-1)
        # 乙：旧已完成 + 新进行中（最新）-> 按最新算，未完成。
        self.make_claim(item, "测试学生乙",
                        status=ClaimRecord.Status.COMPLETED,
                        claimed_offset_days=-10)
        self.make_claim(item, "测试学生乙", claimed_offset_days=-1)
        # 丙退回、丁放弃：单列不进分母。
        self.make_claim(item, "测试学生丙",
                        status=ClaimRecord.Status.WITHDRAWN)
        self.make_claim(item, "测试学生丁",
                        status=ClaimRecord.Status.ABANDONED)

        row = self.row_for(item)
        self.assertEqual(row["claimed_count"], 2)
        self.assertEqual(row["withdrawn_count"], 2)
        self.assertEqual(row["completed_count"], 0)
        names = {student["name"] for student in row["students"]}
        self.assertEqual(names, {"测试学生甲", "测试学生乙"})
        separate = {student["name"] for student in row["withdrawn_students"]}
        self.assertEqual(separate, {"测试学生丙", "测试学生丁"})

    def test_exclusions_filtered_from_denominator_and_list(self):
        item = self.make_item(_normal_episodes(2))
        # exclusions 全局排除名单中的身份（与日报 EX 同构）。
        self.make_claim(item, "洪铭浩", school="广州新华学院")
        self.make_claim(item, "测试学生甲")
        row = self.row_for(item)
        self.assertEqual(row["claimed_count"], 1)
        self.assertEqual(row["excluded_count"], 1)
        self.client.force_login(self.teacher)
        response = self.client.get(reverse(
            "teacher-library-progress-detail",
            kwargs={"library_item_id": item.library_item_id},
        ))
        self.assertNotIn("洪铭浩", response.content.decode("utf-8"))

    def test_pending_confirm_claim_counts_and_is_labelled(self):
        item = self.make_item(_normal_episodes(2))
        self.make_claim(item, "测试学生甲", with_assignment=False)
        self.add_watched("测试学生甲", [_url(1)])
        row = self.student_row(item, "测试学生甲")
        self.assertTrue(row["pending_confirm"])
        self.assertEqual(row["bucket"], "in_progress")
        self.assertEqual(row["recognized"], 1)
        self.client.force_login(self.teacher)
        response = self.client.get(reverse(
            "teacher-library-progress-detail",
            kwargs={"library_item_id": item.library_item_id},
        ))
        self.assertIn("待确认身份，未建作业",
                      response.content.decode("utf-8"))


class EvidenceCaliberTests(LibraryProgressBase):
    def test_verification_and_optional_not_in_episode_denominator(self):
        episodes = _normal_episodes(3) + [
            ("链路验证题", _url(101)),
            ("拓展可选集", _url(102)),
            ("实验验证方法", _url(103)),
        ]
        # episode_count 人工填错也不用：分母按 MD 必做集算。
        # “实验验证方法”是正常课名，裸“验证”不剔。
        item = self.make_item(episodes, episode_count=999)
        self.make_claim(item, "测试学生甲")
        self.add_watched(
            "测试学生甲",
            [_url(1), _url(2), _url(3), _url(103)],
        )
        row = self.row_for(item)
        self.assertEqual(row["total_episodes"], 4)
        self.assertEqual(row["filtered_episodes"], 2)
        student = self.student_row(item, "测试学生甲")
        self.assertEqual(student["recognized"], 4)
        self.assertEqual(student["bucket"], "completed")

    def test_required_episodes_unit(self):
        kept, filtered = required_episodes(_md([
            ("第一集", _url(1)),
            ("同步验证卡", _url(2)),
        ]))
        self.assertEqual(len(kept), 1)
        self.assertEqual(filtered, 1)

    def test_baseline_evidence_from_manifest(self):
        item = self.make_item(_normal_episodes(2))
        self.make_claim(item, "测试学生甲")
        self._write_manifest([{
            "student_id": "26-TEST-001",
            "name": "测试学生甲",
            "school": SCHOOL,
            "episodes": [
                {"key": "BV0000000001:P1", "url": _url(1),
                 "baseline_source": "sheet"},
                {"key": "BV0000000002:P1", "url": _url(2)},
            ],
            "sheet_baseline_credit": {"count": 0},
        }])
        row = self.student_row(item, "测试学生甲")
        self.assertEqual(row["recognized"], 1)
        self.assertEqual(row["evidence_counts"]["baseline"], 1)
        self.assertEqual(row["bucket"], "in_progress")

    def test_manifest_missing_passes_empty_and_labels(self):
        item = self.make_item(_normal_episodes(2))
        self.make_claim(item, "测试学生甲")
        self.add_watched("测试学生甲", [_url(1)])
        with self.settings(
            PERSONAL_LINEAGE_MANIFEST_PATH=Path(self.tmp.name) / "nope.json",
        ):
            result = build_library_item_progress(item, now=self.now)
            self.assertTrue(result["baseline_missing"])
            student = result["row"]["students"][0]
            self.assertEqual(student["recognized"], 1)
            self.assertEqual(student["bucket"], "in_progress")
            self.client.force_login(self.teacher)
            response = self.client.get(reverse("teacher-library-progress"))
            self.assertIn("基线暂缺", response.content.decode("utf-8"))

    def test_progress_unavailable_separate_not_not_started(self):
        item = self.make_item(_normal_episodes(2))
        self.make_claim(item, "测试学生甲")
        self.make_claim(item, "测试学生乙",
                        status=ClaimRecord.Status.COMPLETED)
        with self.settings(
            REVIEW_DATABASE_PATH=Path(self.tmp.name) / "missing.sqlite3",
        ):
            row = build_library_item_progress(item, now=self.now)["row"]
        self.assertEqual(row["unavailable_count"], 1)
        self.assertEqual(row["not_started_count"], 0)
        self.assertEqual(row["completed_count"], 1)
        unavailable = [s for s in row["students"]
                       if s["bucket"] == "unavailable"][0]
        self.assertIsNone(unavailable["percent"])
        self.assertFalse(unavailable["progress_available"])


class FirstSubmissionTests(LibraryProgressBase):
    def test_old_package_match_and_first_submission_min(self):
        item = self.make_item(_normal_episodes(3), title="旧包课")
        claim = self.make_claim(item, "测试学生甲")
        # 旧包提交：assignment_key 对不上认领作业，靠 video 证据匹配。
        review_id = self.add_review(
            "测试学生甲",
            extra={"answer_window_evidence": [
                {"video_url": _url(1), "video_id": _vid(_url(1))},
            ]},
            assignment_key="old-pack-1",
        )
        self.add_submission("测试学生甲", "old-pack-1",
                            "2026-12-01 09:30:00",
                            review_result_id=review_id)
        # 认领作业的直查提交更晚；无关作业的更早回执不能算进来。
        self.add_submission("测试学生甲", claim.assignment.assignment_id,
                            "2026-12-05 10:00:00")
        self.add_submission("测试学生甲", "unrelated-key",
                            "2026-11-01 08:00:00")

        row = self.student_row(item, "测试学生甲")
        self.assertEqual(row["recognized"], 1)
        self.assertEqual(row["evidence_counts"]["submitted"], 1)
        self.assertEqual(row["first_submission_at"], "2026-12-01 09:30")
        self.assertTrue(row["has_submission"])
        self.assertEqual(row["bucket"], "in_progress")

    def test_submission_without_episode_evidence_is_in_progress(self):
        item = self.make_item(_normal_episodes(3))
        claim = self.make_claim(item, "测试学生甲")
        self.add_submission("测试学生甲", claim.assignment.assignment_id,
                            "2026-12-02T11:00:00+08:00")
        row = self.student_row(item, "测试学生甲")
        self.assertEqual(row["recognized"], 0)
        self.assertTrue(row["has_submission"])
        self.assertEqual(row["bucket"], "in_progress")
        self.assertIsNotNone(row["first_submission_at"])


class SpotCheckScenarioTests(LibraryProgressBase):
    def test_257_of_276_overdue_but_in_progress(self):
        """257/276 型：状态已逾期、实际做到 257 集——进行中 + 逾期标记，
        不能按旧基线显示 0/276 未开始。"""
        item = self.make_item(_normal_episodes(276), title="激光焊接型")
        self.make_claim(item, "测试学生甲",
                        status=ClaimRecord.Status.OVERDUE,
                        deadline_offset_days=-2)
        self.add_watched(
            "测试学生甲", [_url(i) for i in range(1, 258)],
        )
        row = self.student_row(item, "测试学生甲")
        self.assertEqual(row["recognized"], 257)
        self.assertEqual(row["total"], 276)
        self.assertEqual(row["percent"], 93.1)
        self.assertEqual(row["bucket"], "in_progress")
        self.assertTrue(row["is_overdue"])

    def test_119_of_121_verification_not_counted(self):
        """119/121 型：必做 121 集做到 119 集，验证/可选集不进分母，
        不误判已完成，也不把验证题算成未交。"""
        episodes = _normal_episodes(121) + [
            ("链路验证题", _url(201)),
            ("同步验证卡", _url(202)),
            ("拓展可选集", _url(203)),
        ]
        item = self.make_item(episodes, title="产品经理型")
        self.make_claim(item, "测试学生甲")
        self.add_watched(
            "测试学生甲", [_url(i) for i in range(1, 120)],
        )
        summary = self.row_for(item)
        self.assertEqual(summary["total_episodes"], 121)
        self.assertEqual(summary["filtered_episodes"], 3)
        row = self.student_row(item, "测试学生甲")
        self.assertEqual(row["recognized"], 119)
        self.assertEqual(row["total"], 121)
        self.assertEqual(row["percent"], 98.3)
        self.assertEqual(row["bucket"], "in_progress")


class PermissionAndEmptyTests(LibraryProgressBase):
    def test_permissions(self):
        item = self.make_item(_normal_episodes(1))
        list_url = reverse("teacher-library-progress")
        detail_url = reverse(
            "teacher-library-progress-detail",
            kwargs={"library_item_id": item.library_item_id},
        )
        # 未登录跳登录。
        response = self.client.get(list_url)
        self.assertEqual(response.status_code, 302)
        # 学生 403。
        self.client.force_login(self.student_user)
        self.assertEqual(self.client.get(list_url).status_code, 403)
        self.assertEqual(self.client.get(detail_url).status_code, 403)
        # 教师 / 只读教师 / 管理员可读。
        for user in (self.teacher, self.readonly, self.admin):
            self.client.force_login(user)
            self.assertEqual(self.client.get(list_url).status_code, 200)
            self.assertEqual(self.client.get(detail_url).status_code, 200)

    def test_empty_library_and_empty_claims(self):
        self.client.force_login(self.teacher)
        response = self.client.get(reverse("teacher-library-progress"))
        self.assertEqual(response.status_code, 200)
        self.assertIn("学习库还是空的", response.content.decode("utf-8"))

        item = self.make_item(_normal_episodes(2), title="零申领课")
        row = self.row_for(item)
        self.assertEqual(row["claimed_count"], 0)
        self.assertIsNone(row["completion_rate"])
        self.assertIsNone(row["average_percent"])
        response = self.client.get(reverse(
            "teacher-library-progress-detail",
            kwargs={"library_item_id": item.library_item_id},
        ))
        self.assertIn("这门课还没有申领", response.content.decode("utf-8"))

    def test_list_bulk_loads_not_per_student_queries(self):
        item = self.make_item(_normal_episodes(2))
        for index in range(10):
            name = "测试学生%02d" % index
            self.make_claim(item, name)
            self.add_watched(name, [_url(1)])
        with CaptureQueriesContext(connection) as captured:
            result = build_library_progress(now=self.now)
        self.assertEqual(result["rows"][0]["claimed_count"], 10)
        # 条目 1 查 + 申领 1 查；评审库走独立只读连接批量查，
        # 不随人数增长。留一点余量给框架级查询。
        self.assertLessEqual(len(captured.captured_queries), 4)


class NavFiveGroupsTests(LibraryProgressBase):
    TEACHER_NAV_URLS = (
        "teacher-today", "teacher-groups", "teacher-dashboard",
        "teacher-grading", "teacher-resubmit-requests", "teacher-schedules",
        "teacher-analytics", "teacher-homework-progress",
        "teacher-v11-group-progress", "teacher-reports",
        "teacher-assignments", "teacher-students", "teacher-notifications",
        "teacher-settings", "teacher-library-progress",
    )

    def _progress_html(self, user):
        self.client.force_login(user)
        response = self.client.get(reverse("teacher-library-progress"))
        self.assertEqual(response.status_code, 200)
        return response.content.decode("utf-8")

    def test_five_groups_all_entries_present(self):
        html = self._progress_html(self.teacher)
        for group_id, label in (
            ("nav-group-homework", "作业"),
            ("nav-group-students", "学生"),
            ("nav-group-grading", "批改"),
            ("nav-group-data", "数据"),
            ("nav-group-settings", "设置"),
        ):
            self.assertIn('id="%s"' % group_id, html)
            self.assertIn('aria-controls="%s-menu"' % group_id, html)
            self.assertIn(">%s</summary>" % label, html)
        self.assertNotIn("更多管理", html)
        for name in self.TEACHER_NAV_URLS:
            self.assertIn(reverse(name), html, "missing nav link: %s" % name)
        for key in ("Escape", "ArrowDown", "ArrowUp"):
            self.assertIn('"%s"' % key, html)
        # 非 staff 教师看不到 staff 入口。
        self.assertNotIn(reverse("account-manage"), html)
        self.assertNotIn(reverse("collaboration-upload"), html)

    def test_staff_entries_inside_groups(self):
        self.teacher.is_staff = True
        self.teacher.save(update_fields=("is_staff",))
        html = self._progress_html(self.teacher)
        self.assertIn(reverse("account-manage"), html)
        self.assertIn(reverse("collaboration-upload"), html)
        # 账号管理在设置组、协作上传在作业组。
        settings_at = html.index('id="nav-group-settings-menu"')
        self.assertGreater(html.index(reverse("account-manage")), settings_at)
        homework_at = html.index('id="nav-group-homework-menu"')
        students_at = html.index('id="nav-group-students-menu"')
        upload_at = html.index(reverse("collaboration-upload"))
        self.assertGreater(upload_at, homework_at)
        self.assertLess(upload_at, students_at)

    def test_readonly_teacher_sees_nav_student_does_not(self):
        html = self._progress_html(self.readonly)
        self.assertIn('id="nav-group-homework"', html)
        self.client.force_login(self.student_user)
        response = self.client.get(reverse("student-dashboard"))
        self.assertEqual(response.status_code, 200)
        student_html = response.content.decode("utf-8")
        self.assertNotIn('id="nav-group-homework"', student_html)
        self.assertNotIn("申领进度", student_html)


class RequiredEpisodesArchiveTests(TestCase):
    """课程册形态集数分母（2026-12-13 口径重算收尾）。

    实证背景：第 1 周册 121 卡，正文说明混有合集入口 + 其他周次
    视频 2 条非本册链接，全文 URL 枚举把分母误报成 123；电子
    143 集有 9 集正常课名带验证后缀括注，按后缀剔除会误报 134。
    """

    def _archive_md(self):
        lines = [
            "# 测试课程册",
            "",
            "平台合集入口：",
            "https://space.bilibili.com/123456/lists/789?type=season",
            "",
            "新增其他周次视频 https://www.bilibili.com/video/BV9999999999/",
            "",
        ]
        cards = [
            ("L001", "第一集", _url(1)),
            ("L002", "电源纹波的测量方法（验证）", _url(2)),
            ("L003", "链路验证题", _url(3)),
            ("L004", "拓展可选集", _url(4)),
            ("L005", "第五集", _url(5)),
            ("L006", "第六集", _url(6)),
        ]
        for card_id, title, url in cards:
            lines.append("%s / %s" % (card_id, title))
            lines.append("")
            lines.append(url)
            lines.append("")
        # 尾部全链接索引：同卡号重复出现不能多算一集。
        lines.append("L001 / 10 %s" % _url(1))
        return "\n".join(lines) + "\n"

    def test_archive_denominator_counts_cards_not_intro_urls(self):
        episodes, filtered = required_episodes(self._archive_md())
        # 6 卡 - 验证题 1 - 可选集 1 = 4；合集入口/其他周次链接不进分母，
        # 课名带验证后缀括注的正常集不剔除。
        self.assertEqual(len(episodes), 4)
        self.assertEqual(filtered, 2)
        titles = [episode["title"] for episode in episodes]
        self.assertIn("电源纹波的测量方法（验证）", titles)
        urls = [episode["url"] for episode in episodes]
        self.assertNotIn(
            "https://space.bilibili.com/123456/lists/789?type=season", urls)
        self.assertNotIn("https://www.bilibili.com/video/BV9999999999", urls)
