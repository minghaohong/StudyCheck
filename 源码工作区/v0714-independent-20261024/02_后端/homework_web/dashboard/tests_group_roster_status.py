# -*- coding: utf-8 -*-
"""Regression tests for GroupRoster.status (prof-20261208 I06) and the
item-27 departed guard (A-status-field.md §3.2).

Covers the patch's documented behaviour against the real code:
- default status is active; paused/exited round-trip;
- an exited roster row for someone NOT in the lineage must NOT appear in
  `unregistered` (the documented "不占在群不在日报名额");
- a lineage student whose roster row is exited must NOT appear in
  `departed_candidates` (item 27 guard) nor `stale_candidates`, but MUST
  appear in `inactive_30d_candidates` (report-only removal candidates).
All fixture names are fake. No real student data.
"""
from __future__ import annotations

import json
import tempfile
from pathlib import Path

from django.core.management import call_command
from django.test import TestCase, override_settings

from dashboard.models import GroupRoster
from dashboard.tests import add_review, create_review_database
from dashboard.tests_prof_batch2 import _manifest_student, _stamp

SCHOOL = "示例学校"


class GroupRosterStatusTests(TestCase):
    def _run_compare(self, students, roster_rows):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        base = Path(tmp.name)
        review_db = base / "review_results.db"
        create_review_database(review_db)
        manifest = base / "personal_episode_lineage.json"
        manifest.write_text(
            json.dumps({"schema": 1, "students": students}, ensure_ascii=False),
            encoding="utf-8",
        )
        for name, days_ago in roster_rows.get("reviews", []):
            add_review(review_db, student_name=name, school_name=SCHOOL,
                       checked_at=_stamp(days_ago), updated_at=_stamp(days_ago),
                       score=80)
        for kwargs in roster_rows.get("roster", []):
            GroupRoster.objects.create(**kwargs)
        out_path = base / "compare.json"
        with override_settings(REVIEW_DATABASE_PATH=review_db,
                               PERSONAL_LINEAGE_MANIFEST_PATH=manifest):
            call_command("compare_group_roster", "--output", str(out_path))
        return json.loads(out_path.read_text(encoding="utf-8"))

    def test_default_status_is_active(self):
        row = GroupRoster.objects.create(group_name="学习群", school_name=SCHOOL,
                                         student_name="默认甲")
        self.assertEqual(row.status, "active")
        self.assertEqual(GroupRoster.objects.get(student_name="默认甲").status, "active")
        GroupRoster.objects.create(group_name="学习群", school_name=SCHOOL,
                                   student_name="暂停乙", status="paused")
        GroupRoster.objects.create(group_name="学习群", school_name=SCHOOL,
                                   student_name="退出丙", status="exited")
        self.assertEqual(
            sorted(GroupRoster.objects.values_list("status", flat=True)),
            ["active", "exited", "paused"])

    def test_exited_row_not_in_unregistered(self):
        students = [_manifest_student(name="在学甲", student_id="s-a", target=44)]
        data = self._run_compare(students, {
            "roster": [
                {"group_name": "学习群", "school_name": SCHOOL,
                 "student_name": "不在谱系乙", "status": "exited"},
            ],
        })
        unregistered = [(r["school"], r["name"]) for r in data["unregistered"]]
        self.assertNotIn((SCHOOL, "不在谱系乙"), unregistered)

    def test_exited_lineage_student_not_departed_but_in_inactive_30d(self):
        students = [
            _manifest_student(name="已退甲", student_id="s-exited", target=44),
            _manifest_student(name="在学丙", student_id="s-active", target=44),
        ]
        data = self._run_compare(students, {
            "reviews": [("已退甲", 40), ("在学丙", 40)],
            "roster": [
                {"group_name": "学习群", "school_name": SCHOOL,
                 "student_name": "已退甲", "status": "exited"},
                {"group_name": "学习群", "school_name": SCHOOL,
                 "student_name": "在学丙", "status": "active"},
            ],
        })
        departed = [(r["school"], r["name"]) for r in data["departed_candidates"]]
        stale = [r["name"] for r in data["stale_candidates"]]
        inactive_30d = [r["name"] for r in data["inactive_30d_candidates"]]
        # control: active + 40d inactive -> stale and inactive_30d
        self.assertIn("在学丙", stale)
        self.assertIn("在学丙", inactive_30d)
        # exited + 40d inactive, still in lineage: must surface in the
        # report-only removal-candidate list, and must NOT be stale ...
        self.assertIn("已退甲", inactive_30d)
        self.assertNotIn("已退甲", stale)
        # ... and must NOT be a departed candidate (item 27 guard).
        self.assertNotIn((SCHOOL, "已退甲"), departed)
