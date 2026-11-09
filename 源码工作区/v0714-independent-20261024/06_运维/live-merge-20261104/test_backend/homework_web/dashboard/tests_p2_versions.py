# -*- coding: utf-8 -*-
"""v0.7.2 版本恢复修正的回归测试（``dashboard/versions.py::restore``）。

锁住两件事：

1. 新版本行**必须**带上本次恢复的快照 / 变更摘要 / 变更原因 / 操作人 ——
   目标 ``task_version`` 的行提前存在时也不能被 ``get_or_create`` 吞掉。
2. 回滚语义是「快照里键存在就按快照写回，值为空也置空」，不是「有值才回滚」。
   旧版本本来为空的时间、文件名、量表版本、正文摘要，恢复后必须真的清空。
"""

import hashlib
import json
from datetime import datetime, timezone as dt_timezone

from django.contrib.auth import get_user_model
from django.db import connection
from django.test import TestCase
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from accounts.models import Profile
from dashboard import versions, views
from dashboard.models import Assignment, AssignmentVersion

SHA_V2 = hashlib.sha256("# v2 正文".encode("utf-8")).hexdigest()
SHA_V1 = hashlib.sha256("# v1 正文".encode("utf-8")).hexdigest()


class VersionRestoreFixTests(TestCase):
    # v1 是"什么都没配"的版本：没有时间窗、没有 Markdown、量表版本为空。
    _BASE_SNAPSHOT = {
        "assignment_id": "ASG-VER-001",
        "title": "光学作业",
        "school_name": "示例学校",
        "audience": "一班",
        "groups": [],
        "task_version": 1,
        "rubric_version": "",
        "instructions": "v1 的要求",
        "required_videos": [],
        "min_learning_seconds": 300,
        "self_check_pass_score": 70,
        "fields_schema": {},
        "rubric": {},
        "source_markdown": "",
        "source_filename": "",
        "source_sha256": "",
        "opens_at": None,
        "deadline_at": None,
        "status": Assignment.Status.PUBLISHED,
        "priority": 50,
        "priority_label": "普通",
    }

    def setUp(self):
        self.teacher = get_user_model().objects.create_user(
            "ver_teacher", password="ExamplePass2026!"
        )
        self.other_teacher = get_user_model().objects.create_user(
            "ver_other", password="ExamplePass2026!"
        )
        self.assignment = Assignment.objects.create(
            assignment_id="ASG-VER-001",
            title="光学作业",
            school_name="示例学校",
            audience="一班",
            status=Assignment.Status.PUBLISHED,
            task_version=2,
            rubric_version="v2",
            instructions="v2 的要求",
            required_videos=["v2 视频"],
            min_learning_seconds=600,
            self_check_pass_score=80,
            fields_schema={"v": "new"},
            rubric={"total": 100},
            source_markdown="# v2 正文",
            source_filename="v2.md",
            source_sha256=SHA_V2,
            opens_at=datetime(2026, 10, 10, 9, 0, tzinfo=dt_timezone.utc),
            deadline_at=datetime(2026, 10, 20, 9, 0, tzinfo=dt_timezone.utc),
            created_by=self.teacher,
        )
        self.v1 = AssignmentVersion.objects.create(
            assignment=self.assignment,
            task_version=1,
            rubric_version="v1",
            snapshot=self._snapshot(1),
            created_by=self.teacher,
        )
        self.v2 = AssignmentVersion.objects.create(
            assignment=self.assignment,
            task_version=2,
            rubric_version="v2",
            snapshot=self._snapshot(
                2,
                rubric_version="v2",
                instructions="v2 的要求",
                required_videos=["v2 视频"],
                min_learning_seconds=600,
                self_check_pass_score=80,
                fields_schema={"v": "new"},
                rubric={"total": 100},
                source_markdown="# v2 正文",
                source_filename="v2.md",
                source_sha256=SHA_V2,
                opens_at="2026-10-10T09:00:00+00:00",
                deadline_at="2026-10-20T09:00:00+00:00",
            ),
            created_by=self.teacher,
        )

    def _snapshot(self, task_version, **overrides):
        data = dict(self._BASE_SNAPSHOT)
        data["task_version"] = task_version
        data.update(overrides)
        return data

    # ------------------------------------------------------------------
    # 缺陷 1：目标版本行提前存在时，defaults 被整体忽略
    # ------------------------------------------------------------------
    def test_restore_writes_full_version_row(self):
        """正常恢复：task_version 自增，新版本行快照/原因/操作人齐全。"""
        v1_snapshot = dict(self.v1.snapshot)
        v2_snapshot = dict(self.v2.snapshot)

        result = versions.restore(self.assignment, 1, user=self.teacher, reason="回退到 v1 规则")

        self.assertTrue(result["ok"])
        self.assertEqual(result["version"], 3)
        self.assertEqual(result["restored_from"], 1)
        self.assertEqual(result["reason"], "回退到 v1 规则")

        self.assignment.refresh_from_db()
        self.assertEqual(self.assignment.task_version, 3)
        self.assertEqual(self.assignment.instructions, "v1 的要求")
        self.assertEqual(self.assignment.required_videos, [])
        self.assertEqual(self.assignment.min_learning_seconds, 300)
        self.assertEqual(self.assignment.self_check_pass_score, 70)
        self.assertEqual(self.assignment.fields_schema, {})
        self.assertEqual(self.assignment.rubric, {})

        # 新版本快照内容取自旧快照，只有 task_version 指向自己这一版
        expected = dict(v1_snapshot, task_version=3)
        v3 = AssignmentVersion.objects.get(assignment=self.assignment, task_version=3)
        self.assertEqual(v3.snapshot, expected)
        self.assertEqual(v3.change_reason, "回退到 v1 规则")
        self.assertEqual(v3.created_by, self.teacher)
        self.assertEqual(v3.rubric_version, "")
        self.assertEqual(
            v3.change_summary,
            versions.diff_snapshots(v2_snapshot, expected),
        )
        self.assertEqual(result["changes"], v3.change_summary)

        # 历史版本不可改写
        self.v1.refresh_from_db()
        self.v2.refresh_from_db()
        self.assertEqual(self.v1.snapshot, v1_snapshot)
        self.assertEqual(self.v2.snapshot, v2_snapshot)

    def test_restore_overwrites_existing_target_version_row(self):
        """目标版本行已存在（并发/历史脏行）时必须被本次恢复覆盖，而不是留脏数据。"""
        stale = AssignmentVersion.objects.create(
            assignment=self.assignment,
            task_version=3,
            rubric_version="v0-stale",
            snapshot={"title": "脏快照", "instructions": "脏规则"},
            change_reason="脏记录",
            change_summary=[{"field": "title", "label": "作业名称", "before": "a", "after": "b"}],
            created_by=self.other_teacher,
        )

        result = versions.restore(self.assignment, 1, user=self.teacher)

        self.assertTrue(result["ok"])
        self.assertEqual(result["version"], 3)
        self.assertEqual(
            AssignmentVersion.objects.filter(assignment=self.assignment, task_version=3).count(), 1
        )
        stale.refresh_from_db()
        self.assertEqual(stale.snapshot, dict(self.v1.snapshot, task_version=3))
        self.assertEqual(stale.change_reason, "从 v1 恢复")
        self.assertEqual(stale.created_by, self.teacher)
        self.assertEqual(stale.rubric_version, "")

    # ------------------------------------------------------------------
    # 缺陷 2：快照与正文一致性
    # ------------------------------------------------------------------
    def test_restore_clears_times_that_were_empty_in_target_version(self):
        """旧版 opens_at / deadline_at 为空 ⇒ 恢复后必须清空，不能保留新版时间。"""
        self.assertIsNotNone(self.assignment.opens_at)
        self.assertIsNotNone(self.assignment.deadline_at)

        versions.restore(self.assignment, 1, user=self.teacher)

        self.assignment.refresh_from_db()
        self.assertIsNone(self.assignment.opens_at)
        self.assertIsNone(self.assignment.deadline_at)

    def test_restore_restores_times_when_target_version_had_them(self):
        """反向校验：旧版有时间而当前没有时，恢复要把时间写回去。"""
        AssignmentVersion.objects.create(
            assignment=self.assignment,
            task_version=3,
            rubric_version="v3",
            snapshot=self._snapshot(3, opens_at=None, deadline_at=None),
            created_by=self.teacher,
        )
        Assignment.objects.filter(pk=self.assignment.pk).update(
            task_version=3, opens_at=None, deadline_at=None
        )
        self.assignment.refresh_from_db()

        versions.restore(self.assignment, 2, user=self.teacher)

        self.assignment.refresh_from_db()
        self.assertEqual(self.assignment.task_version, 4)
        self.assertEqual(
            self.assignment.opens_at, datetime(2026, 10, 10, 9, 0, tzinfo=dt_timezone.utc)
        )
        self.assertEqual(
            self.assignment.deadline_at, datetime(2026, 10, 20, 9, 0, tzinfo=dt_timezone.utc)
        )

    def test_restore_clears_source_fields_that_were_empty_in_target_version(self):
        """旧版没有 Markdown ⇒ 恢复后正文/文件名/摘要全部清空，不残留新版值。"""
        versions.restore(self.assignment, 1, user=self.teacher)

        self.assignment.refresh_from_db()
        self.assertEqual(self.assignment.source_markdown, "")
        self.assertEqual(self.assignment.source_filename, "")
        # 空正文不能写成「空字符串的 sha256」
        self.assertEqual(self.assignment.source_sha256, "")
        self.assertEqual(self.assignment.rubric_version, "")

    def test_restore_recomputes_digest_when_target_snapshot_has_no_sha256(self):
        """旧版有正文但摘要缺失时，按正文重算，保证正文与摘要一致。"""
        v1 = AssignmentVersion.objects.get(assignment=self.assignment, task_version=1)
        v1.snapshot = dict(
            v1.snapshot,
            source_markdown="# v1 正文",
            source_filename="v1.md",
            source_sha256="",
        )
        v1.save(update_fields=["snapshot"])

        versions.restore(self.assignment, 1, user=self.teacher)

        self.assignment.refresh_from_db()
        self.assertEqual(self.assignment.source_markdown, "# v1 正文")
        self.assertEqual(self.assignment.source_filename, "v1.md")
        self.assertEqual(self.assignment.source_sha256, SHA_V1)

    def test_restore_derives_digest_from_restored_markdown(self):
        """快照内正文与摘要不一致时，摘要以正文为准（锁住回滚顺序）。"""
        v1 = AssignmentVersion.objects.get(assignment=self.assignment, task_version=1)
        v1.snapshot = dict(
            v1.snapshot,
            source_markdown="# v1 正文",
            source_filename="v1.md",
            source_sha256=SHA_V2,  # 故意写成新版本的摘要
        )
        v1.save(update_fields=["snapshot"])

        versions.restore(self.assignment, 1, user=self.teacher)

        self.assignment.refresh_from_db()
        self.assertEqual(self.assignment.source_markdown, "# v1 正文")
        self.assertEqual(self.assignment.source_sha256, SHA_V1)

    def test_restore_keeps_identity_fields_and_aligns_snapshot(self):
        """恢复只回滚规则：作业名称等身份字段保持现值，但快照要写现值。"""
        self.assignment.title = "光学作业（修订）"
        self.assignment.save(update_fields=["title", "updated_at"])
        v2 = AssignmentVersion.objects.get(assignment=self.assignment, task_version=2)
        v2.snapshot = dict(v2.snapshot, title="光学作业（修订）")
        v2.save(update_fields=["snapshot"])

        versions.restore(self.assignment, 1, user=self.teacher)

        self.assignment.refresh_from_db()
        self.assertEqual(self.assignment.title, "光学作业（修订）")
        v3 = AssignmentVersion.objects.get(assignment=self.assignment, task_version=3)
        self.assertEqual(v3.snapshot["title"], "光学作业（修订）")
        self.assertNotIn("title", [item["field"] for item in v3.change_summary])

    # ------------------------------------------------------------------
    # 既有约定：错误分支
    # ------------------------------------------------------------------
    def test_restore_unknown_version_returns_error(self):
        """恢复到不存在的版本：返回错误结构，不落版本行、不改 task_version。"""
        result = versions.restore(self.assignment, 9, user=self.teacher)

        self.assertFalse(result["ok"])
        self.assertIsNone(result["version"])
        self.assertIn("v9", result["error"])
        self.assignment.refresh_from_db()
        self.assertEqual(self.assignment.task_version, 2)
        self.assertEqual(AssignmentVersion.objects.filter(assignment=self.assignment).count(), 2)

    def test_restore_current_version_is_rejected(self):
        """恢复到当前版本：明确拒绝，不产生新版本行。"""
        result = versions.restore(self.assignment, 2, user=self.teacher)

        self.assertFalse(result["ok"])
        self.assertIn("无需恢复", result["error"])
        self.assignment.refresh_from_db()
        self.assertEqual(self.assignment.task_version, 2)
        self.assertEqual(AssignmentVersion.objects.filter(assignment=self.assignment).count(), 2)


class SnapshotKeyGuardTests(TestCase):
    """护栏：versions 手写的键集合不能和 views._rule_snapshot() 悄悄漂移。"""

    def setUp(self):
        self.teacher = get_user_model().objects.create_user(
            "guard_teacher", password="ExamplePass2026!"
        )
        self.assignment = Assignment.objects.create(
            title="护栏作业",
            school_name="示例学校",
            created_by=self.teacher,
        )

    def test_rule_snapshot_keys_match_views(self):
        self.assertEqual(
            set(versions.RULE_SNAPSHOT_KEYS),
            set(views._rule_snapshot(self.assignment).keys()),
        )

    def test_restorable_fields_are_snapshot_keys_and_have_coercion(self):
        self.assertTrue(
            set(versions.RESTORABLE_RULE_FIELDS) <= set(versions.RULE_SNAPSHOT_KEYS)
        )
        self.assertEqual(set(versions._COERCE), set(versions.RESTORABLE_RULE_FIELDS))

    def test_source_markdown_precedes_sha256(self):
        """顺序即回滚顺序：摘要的转换函数要读本次已回滚的正文。"""
        order = versions.RESTORABLE_RULE_FIELDS
        self.assertLess(order.index("source_markdown"), order.index("source_sha256"))


class NormalizeSnapshotTests(TestCase):
    """normalize_snapshot 是「快照是否已过期」的判断口径，先单独锁住它。"""

    def setUp(self):
        self.teacher = get_user_model().objects.create_user(
            "normalize_teacher", password="ExamplePass2026!"
        )
        self.assignment = Assignment.objects.create(
            title="归一作业",
            school_name="示例学校",
            audience="一班",
            instructions="新版要求",
            created_by=self.teacher,
        )

    def _live(self):
        return views._rule_snapshot(self.assignment)

    def test_task_version_is_ignored(self):
        live = self._live()
        older = dict(live, task_version=1)
        self.assertEqual(
            versions.normalize_snapshot(older), versions.normalize_snapshot(live)
        )
        self.assertNotIn("task_version", versions.normalize_snapshot(older))

    def test_time_offset_and_missing_digest_are_normalized(self):
        live = dict(self._live(), opens_at="2026-10-10T09:00:00+00:00")
        live["source_markdown"] = "# 正文"
        live["source_sha256"] = versions._sha256_of("# 正文")
        older = dict(live, opens_at="2026-10-10T17:00:00+08:00")
        older.pop("source_sha256")

        normalized = versions.normalize_snapshot(older)

        self.assertEqual(normalized["opens_at"], "2026-10-10T09:00:00+00:00")
        self.assertEqual(normalized["source_sha256"], versions._sha256_of("# 正文"))
        self.assertEqual(normalized, versions.normalize_snapshot(live))

    def test_null_time_stays_null(self):
        self.assertIsNone(versions.normalize_snapshot({"opens_at": ""})["opens_at"])

    def test_identity_field_difference_is_visible(self):
        """身份字段不能被替换成现值，否则发布路径的 status 永远刷不进快照。"""
        live = dict(self._live(), status=Assignment.Status.PUBLISHED)
        older = dict(live, status=Assignment.Status.DRAFT)
        self.assertNotEqual(
            versions.normalize_snapshot(older), versions.normalize_snapshot(live)
        )

    def test_partial_legacy_snapshot_is_not_equal(self):
        """键不全的历史快照必须判为过期，否则永远不会被刷新成完整快照。"""
        live = self._live()
        self.assertNotEqual(
            versions.normalize_snapshot({"instructions": live["instructions"]}),
            versions.normalize_snapshot(live),
        )

    def test_unknown_meta_keys_are_dropped(self):
        live = self._live()
        noisy = dict(live, snapshot_of="v0.6-legacy", extra_meta={"x": 1})
        self.assertEqual(
            versions.normalize_snapshot(noisy), versions.normalize_snapshot(live)
        )

    def test_stale_rule_field_is_detected(self):
        live = dict(self._live(), instructions="新版要求")
        changed = versions.normalize_snapshot(dict(live, instructions="旧版要求"))

        self.assertNotEqual(changed, versions.normalize_snapshot(live))
        self.assertEqual(changed["instructions"], "旧版要求")


class EnsureAssignmentSnapshotTests(TestCase):
    """``_ensure_assignment_snapshot()``：命中已有行要刷新，而不是静默丢 defaults。"""

    def setUp(self):
        self.teacher = get_user_model().objects.create_user(
            "ensure_teacher", password="ExamplePass2026!"
        )
        self.other_teacher = get_user_model().objects.create_user(
            "ensure_other", password="ExamplePass2026!"
        )
        self.assignment = Assignment.objects.create(
            assignment_id="ASG-ENS-001",
            title="快照作业",
            school_name="示例学校",
            audience="一班",
            status=Assignment.Status.PUBLISHED,
            task_version=2,
            rubric_version="v2",
            instructions="v2 要求",
            created_by=self.teacher,
        )

    def _live(self):
        return views._rule_snapshot(self.assignment)

    def _writes(self, captured):
        return [
            query["sql"]
            for query in captured.captured_queries
            if query["sql"].lstrip().upper().startswith(("INSERT", "UPDATE"))
        ]

    def test_first_call_creates_row_with_diff(self):
        AssignmentVersion.objects.create(
            assignment=self.assignment,
            task_version=1,
            rubric_version="v1",
            snapshot=dict(self._live(), instructions="v1 要求", task_version=1),
            created_by=self.teacher,
        )

        row = views._ensure_assignment_snapshot(
            self.assignment, created_by=self.teacher, change_reason="首次发布"
        )

        self.assertEqual(row.task_version, 2)
        self.assertEqual(row.snapshot, self._live())
        self.assertEqual(row.change_reason, "首次发布")
        self.assertEqual(row.created_by, self.teacher)
        self.assertEqual([item["field"] for item in row.change_summary], ["instructions"])

    def test_stale_row_is_refreshed_and_metadata_preserved(self):
        AssignmentVersion.objects.create(
            assignment=self.assignment,
            task_version=1,
            rubric_version="v1",
            snapshot=dict(self._live(), instructions="v1 要求", task_version=1),
            created_by=self.teacher,
        )
        stale = AssignmentVersion.objects.create(
            assignment=self.assignment,
            task_version=2,
            rubric_version="v2",
            snapshot={"instructions": "旧快照"},  # 键不全且内容过期
            change_reason="人工补的旧行",
            change_summary=[{"field": "title", "label": "作业名称", "before": "a", "after": "b"}],
            created_by=self.other_teacher,
        )
        created_at = stale.created_at

        row = views._ensure_assignment_snapshot(
            self.assignment, created_by=self.teacher, change_reason="新原因"
        )

        stale.refresh_from_db()
        self.assertEqual(row.pk, stale.pk)
        self.assertEqual(stale.snapshot, self._live())
        # 元数据一个字都不动
        self.assertEqual(stale.change_reason, "人工补的旧行")
        self.assertEqual(stale.created_by, self.other_teacher)
        self.assertEqual(stale.created_at, created_at)
        # 规则确实变了 → 摘要重算
        self.assertEqual([item["field"] for item in stale.change_summary], ["instructions"])
        self.assertEqual(
            AssignmentVersion.objects.filter(assignment=self.assignment).count(), 2
        )

    def test_early_exit_keeps_restore_reason_and_writes_nothing(self):
        row = AssignmentVersion.objects.create(
            assignment=self.assignment,
            task_version=2,
            rubric_version="v2",
            snapshot=self._live(),
            change_reason="从 v1 恢复",
            created_by=self.teacher,
        )

        with CaptureQueriesContext(connection) as captured:
            result = views._ensure_assignment_snapshot(
                self.assignment, created_by=self.other_teacher, change_reason="别覆盖我"
            )

        self.assertEqual(result.pk, row.pk)
        self.assertEqual(self._writes(captured), [])
        row.refresh_from_db()
        self.assertEqual(row.change_reason, "从 v1 恢复")
        self.assertEqual(row.created_by, self.teacher)

    def test_identity_only_change_refreshes_snapshot_without_summary(self):
        """发布路径：status draft→published 只刷快照，不污染 change_summary。"""
        stored_summary = [
            {"field": "instructions", "label": "学习要求", "before": "a", "after": "b"}
        ]
        row = AssignmentVersion.objects.create(
            assignment=self.assignment,
            task_version=2,
            rubric_version="v2",
            snapshot=dict(
                self._live(),
                status=Assignment.Status.DRAFT,
                task_version=2,
            ),
            change_reason="发布前",
            change_summary=stored_summary,
            created_by=self.teacher,
        )
        # 模拟发布路径：先落状态，再调 _ensure
        self.assignment.status = Assignment.Status.PUBLISHED
        self.assignment.save(update_fields=["status", "updated_at"])

        views._ensure_assignment_snapshot(self.assignment, created_by=self.teacher)

        row.refresh_from_db()
        self.assertEqual(row.snapshot["status"], Assignment.Status.PUBLISHED)
        self.assertEqual(row.change_reason, "发布前")
        self.assertNotIn("status", [item["field"] for item in row.change_summary])
        self.assertEqual(row.change_summary, stored_summary)

    def test_refresh_is_idempotent(self):
        AssignmentVersion.objects.create(
            assignment=self.assignment,
            task_version=2,
            rubric_version="v2",
            snapshot={"instructions": "旧快照"},
            change_reason="旧",
            created_by=self.teacher,
        )

        views._ensure_assignment_snapshot(self.assignment, created_by=self.teacher)  # 首次刷新

        with CaptureQueriesContext(connection) as captured:
            views._ensure_assignment_snapshot(self.assignment, created_by=self.teacher)

        self.assertEqual(self._writes(captured), [])


class RestoreApiIntegrationTests(TestCase):
    """端到端：恢复接口走完后，`_ensure_assignment_snapshot` 不得冲掉恢复原因。"""

    def setUp(self):
        self.teacher = get_user_model().objects.create_user(
            "restore_api_teacher", password="ExamplePass2026!"
        )
        self.teacher.profile.role = Profile.Role.TEACHER
        self.teacher.profile.save(update_fields=("role",))

        self.assignment = Assignment.objects.create(
            assignment_id="ASG-API-001",
            title="接口作业",
            school_name="示例学校",
            status=Assignment.Status.PUBLISHED,
            task_version=2,
            instructions="v2 要求",
            created_by=self.teacher,
        )
        AssignmentVersion.objects.create(
            assignment=self.assignment,
            task_version=1,
            rubric_version="v1",
            snapshot=dict(
                views._rule_snapshot(self.assignment),
                instructions="v1 要求",
                task_version=1,
            ),
            created_by=self.teacher,
        )
        AssignmentVersion.objects.create(
            assignment=self.assignment,
            task_version=2,
            rubric_version="v1",
            snapshot=dict(views._rule_snapshot(self.assignment), task_version=2),
            created_by=self.teacher,
        )

    def test_restore_endpoint_keeps_reason_and_creates_single_row(self):
        self.client.force_login(self.teacher)

        response = self.client.post(
            reverse("teacher-api-version-restore", args=[self.assignment.pk, 1]),
            data=json.dumps({"reason": "回退到 v1"}),
            content_type="application/json",
        )

        self.assertEqual(response.status_code, 200)
        self.assignment.refresh_from_db()
        self.assertEqual(self.assignment.task_version, 3)
        self.assertEqual(self.assignment.instructions, "v1 要求")

        rows = AssignmentVersion.objects.filter(assignment=self.assignment)
        self.assertEqual(sorted(rows.values_list("task_version", flat=True)), [1, 2, 3])
        v3 = rows.get(task_version=3)
        # 恢复原因必须活着穿过后续的 _ensure_assignment_snapshot
        self.assertEqual(v3.change_reason, "回退到 v1")
        self.assertEqual(v3.created_by, self.teacher)
        self.assertEqual(v3.snapshot["instructions"], "v1 要求")
        self.assertEqual(v3.snapshot["task_version"], 3)
