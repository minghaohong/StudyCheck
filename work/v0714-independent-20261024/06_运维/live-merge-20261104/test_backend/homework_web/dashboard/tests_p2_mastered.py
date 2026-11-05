# -*- coding: utf-8 -*-
"""v0.7.2 错题「已掌握」标记（MasteredIssue）的模型层测试。

历史问题：v0.7.1 的这个标记只写浏览器 localStorage，换机、清缓存、重装就
全丢，学习档案导出也带不走。

本组用例锁死模型层的三件事：

1. ``(student_ref, assignment_key, issue_key)`` 唯一，重复标记只能是同一行；
2. 同一行可以反复 upsert（幂等），删除要真的删掉；
3. 不同学生、不同作业之间互不串号。

外加一条**部署守卫**：仓库里没有任何启动/部署脚本执行 ``manage.py migrate``
（见 server/deploy-v051-cloud.sh），0011/0012 没跑就等于新表不存在、降级逻辑
会「静默不生效」。所以这里直接断言迁移已应用、表真的存在、且没有待跑的迁移。
"""

from django.db import IntegrityError, connection, transaction
from django.db.migrations.executor import MigrationExecutor
from django.db.migrations.recorder import MigrationRecorder
from django.test import TestCase

from dashboard.models import MasteredIssue

SCHOOL = "示例学校"
STUDENT_A = "张三"
STUDENT_B = "李四"
SID_A = "张三@示例学校"
SID_B = "李四@示例学校"
ASSIGNMENT = "A-1"
ISSUE = "分数加减"


def make_issue(**overrides) -> MasteredIssue:
    payload = {
        "student_ref": SID_A,
        "school_name": SCHOOL,
        "student_name": STUDENT_A,
        "assignment_key": ASSIGNMENT,
        "issue_key": ISSUE,
        "issue_message": "同分母相加忘记约分。",
        "mastered_at": "2026-10-20T09:00:00+00:00",
    }
    payload.update(overrides)
    return MasteredIssue.objects.create(**payload)


class MasteredIssueModelTests(TestCase):
    def test_unique_constraint_rejects_duplicate(self):
        make_issue()
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                make_issue()

    def test_unique_constraint_is_created_by_migration(self):
        with connection.cursor() as cursor:
            constraints = connection.introspection.get_constraints(
                cursor, MasteredIssue._meta.db_table
            )
        unique = [name for name, meta in constraints.items() if meta.get("unique")]
        self.assertIn("unique_mastered_issue", unique)

    def test_upsert_is_idempotent(self):
        make_issue()
        for _ in range(3):
            MasteredIssue.objects.update_or_create(
                student_ref=SID_A,
                assignment_key=ASSIGNMENT,
                issue_key=ISSUE,
                defaults={
                    "school_name": SCHOOL,
                    "student_name": STUDENT_A,
                    "issue_message": "同分母相加忘记约分。",
                    "mastered_at": "2026-10-21T09:00:00+00:00",
                },
            )
        rows = MasteredIssue.objects.filter(student_ref=SID_A)
        self.assertEqual(rows.count(), 1)
        self.assertEqual(rows.first().mastered_at.isoformat(), "2026-10-21T09:00:00+00:00")

    def test_delete_removes_row(self):
        make_issue()
        deleted, _ = MasteredIssue.objects.filter(
            student_ref=SID_A, assignment_key=ASSIGNMENT, issue_key=ISSUE
        ).delete()
        self.assertEqual(deleted, 1)
        self.assertEqual(MasteredIssue.objects.count(), 0)

    def test_same_issue_in_two_assignments_coexist(self):
        make_issue()
        make_issue(assignment_key="A-2")
        self.assertEqual(MasteredIssue.objects.filter(student_ref=SID_A).count(), 2)

    def test_cross_student_isolation(self):
        make_issue()
        make_issue(
            student_ref=SID_B,
            student_name=STUDENT_B,
            issue_key="单位换算",
            issue_message="米和厘米混淆。",
        )
        mine = MasteredIssue.objects.filter(student_ref=SID_A)
        self.assertEqual(mine.count(), 1)
        self.assertEqual(mine.first().issue_key, ISSUE)

        theirs = MasteredIssue.objects.filter(school_name=SCHOOL, student_name=STUDENT_B)
        self.assertEqual(theirs.count(), 1)
        self.assertEqual(theirs.first().issue_key, "单位换算")
        self.assertFalse(theirs.filter(issue_key=ISSUE).exists())

    def test_school_and_name_fallback_matches_same_student(self):
        """没有 student_id 的老数据只有「学校 + 姓名」，也要能查到自己的标记。"""
        make_issue(student_ref="张三@示例学校")
        matched = MasteredIssue.objects.filter(school_name=SCHOOL, student_name=STUDENT_A)
        self.assertEqual(matched.count(), 1)

    def test_newest_mastered_first(self):
        make_issue(issue_key="old", mastered_at="2026-10-01T09:00:00+00:00")
        make_issue(issue_key="new", mastered_at="2026-10-20T09:00:00+00:00")
        keys = list(MasteredIssue.objects.values_list("issue_key", flat=True))
        self.assertEqual(keys, ["new", "old"])


class MigrationGuardTests(TestCase):
    """部署守卫：迁移必须在库里真的跑过，否则线上只是「静默不生效」。"""

    def test_0012_migration_is_recorded_as_applied(self):
        applied = set(
            MigrationRecorder.Migration.objects.filter(app="dashboard").values_list("name", flat=True)
        )
        self.assertIn("0012_masteredissue", applied)

    def test_mastered_table_exists_in_database(self):
        with connection.cursor() as cursor:
            tables = set(connection.introspection.table_names(cursor))
        self.assertIn(MasteredIssue._meta.db_table, tables)

    def test_no_pending_dashboard_migrations(self):
        """以后再改 models 却忘了 makemigrations，这条会先炸。"""
        executor = MigrationExecutor(connection)
        plan = executor.migration_plan(executor.loader.graph.leaf_nodes())
        pending = [f"{migration.app_label}.{migration.name}" for migration, _ in plan
                   if migration.app_label == "dashboard"]
        self.assertEqual(pending, [])
