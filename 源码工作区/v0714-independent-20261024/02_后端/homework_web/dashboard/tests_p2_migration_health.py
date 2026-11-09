# -*- coding: utf-8 -*-
"""部署预检（`dashboard/migration_health.py`）测试。

这层逻辑的价值全在**三态区分**上：
「全部已应用」与「探测失败」都不能被当成同一件事，否则漏跑迁移时
health 会谎报健康，而这正是本项目最容易踩的坑（部署脚本里没有 migrate）。
"""

import builtins
from unittest import mock

from django.test import TestCase

from dashboard import migration_health


class PendingMigrationsTests(TestCase):
    def test_migrated_test_database_reports_empty(self):
        # 测试库在跑用例前会应用全部迁移，这里应为空列表而非 None
        pending = migration_health.pending_migrations()
        self.assertEqual(pending, [])

    def test_probe_failure_returns_none_not_empty(self):
        with mock.patch.object(
            migration_health, "MigrationExecutor", side_effect=RuntimeError("db down")
        ):
            self.assertIsNone(migration_health.pending_migrations())

    def test_status_is_ok_when_nothing_pending(self):
        status = migration_health.migration_status()
        self.assertEqual(status["state"], "ok")
        self.assertEqual(status["pending"], [])
        self.assertIn("最新", status["message"])

    def test_status_distinguishes_unknown_from_ok(self):
        with mock.patch.object(
            migration_health, "pending_migrations", return_value=None
        ):
            status = migration_health.migration_status()
        # 关键：不能退化成 ok
        self.assertEqual(status["state"], "unknown")
        self.assertEqual(status["pending"], [])

    def test_status_lists_pending_migrations(self):
        with mock.patch.object(
            migration_health,
            "pending_migrations",
            return_value=[("dashboard", "0012_masteredissue"), ("dashboard", "0013_x")],
        ):
            status = migration_health.migration_status()
        self.assertEqual(status["state"], "pending")
        self.assertEqual(
            status["pending"],
            ["dashboard.0012_masteredissue", "dashboard.0013_x"],
        )
        self.assertIn("migrate", status["message"])
        self.assertIn("静默降级", status["message"])

    def test_dependency_status_is_well_formed(self):
        status = migration_health.dependency_status()
        self.assertIn(status["state"], {"ok", "missing"})
        self.assertIsInstance(status["missing"], list)
        self.assertTrue(status["message"])
        for item in status["missing"]:
            # 运维看到的是「哪个功能受影响」，不能只有一个包名
            self.assertIn("impact", item)

    def test_dependency_status_reports_missing_openpyxl(self):
        """openpyxl 缺失时必须点名「导出会降级成 CSV」，不能只说缺个包。"""
        real_import = builtins.__import__

        def _fake(name, *args, **kwargs):
            if name == "openpyxl":
                raise ImportError("no module named openpyxl")
            return real_import(name, *args, **kwargs)

        with mock.patch.object(builtins, "__import__", _fake):
            status = migration_health.dependency_status()

        self.assertEqual(status["state"], "missing")
        self.assertTrue(any(item["module"] == "openpyxl" for item in status["missing"]))
        self.assertIn("CSV", status["message"])
        self.assertIn("pip install", status["message"])

    def test_backwards_plan_is_not_counted_as_pending(self):
        """回滚计划里的迁移不是「未应用」，不能误报。"""

        class _FakeMigration:
            app_label = "dashboard"
            name = "0009_old"

        class _FakeExecutor:
            def __init__(self, *args, **kwargs):
                class _Loader:
                    class graph:
                        @staticmethod
                        def leaf_nodes():
                            return []

                self.loader = _Loader()

            def migration_plan(self, targets):
                return [(_FakeMigration(), True), (_FakeMigration(), False)]

        with mock.patch.object(migration_health, "MigrationExecutor", _FakeExecutor):
            pending = migration_health.pending_migrations()
        self.assertEqual(pending, [("dashboard", "0009_old")])
