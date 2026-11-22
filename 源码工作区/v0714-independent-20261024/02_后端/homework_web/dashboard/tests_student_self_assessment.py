# -*- coding: utf-8 -*-
"""学生自评的读取与回退（2026-11-20）。

背景：学生在提交前写的一句话，随上传 JSON 的
``results[0].extra.student_self_assessment`` 上云，落在 ``review_results.extra_json``。
教师端详情页要能读到；读不到时必须显示「学生未填写自评」，
不能拿 AI 的结论顶替学生的话，也不能因为一条脏数据让整页打不开。

三个分支各一条用例：
1. 老库没有 ``extra_json`` 列（更早的收件端版本）——补空串，不报错；
2. 有该列且写了自评——原样读回；
3. 该列内容被写坏——回退成空串。
"""

import json
import sqlite3
import tempfile
from contextlib import closing
from pathlib import Path

from django.test import SimpleTestCase

from dashboard.review_repository import get_record
from dashboard.tests import add_review, create_review_database

SELF_ASSESSMENT = "第二题的例子太笼统，下次先写结论再补证据。"


class StudentSelfAssessmentReadTest(SimpleTestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.db = Path(self.tmp.name) / "review_results.sqlite3"
        create_review_database(self.db)

    def _add_extra_column(self) -> None:
        with closing(sqlite3.connect(self.db)) as connection:
            connection.execute(
                "ALTER TABLE review_results ADD COLUMN extra_json TEXT NOT NULL DEFAULT '{}'"
            )
            connection.commit()

    def _set_extra(self, record_id: int, raw: str) -> None:
        with closing(sqlite3.connect(self.db)) as connection:
            connection.execute(
                "UPDATE review_results SET extra_json = ? WHERE id = ?", (raw, record_id)
            )
            connection.commit()

    def test_old_database_without_extra_column_is_safe(self):
        """缺列时补空串：历史库的详情页只是少一块，不能 500。"""
        record_id = add_review(self.db)
        record = get_record(self.db, record_id)
        self.assertIsNotNone(record)
        self.assertEqual(record.student_self_assessment, "")

    def test_self_assessment_is_read_verbatim(self):
        self._add_extra_column()
        record_id = add_review(self.db)
        self._set_extra(
            record_id,
            json.dumps(
                {
                    "student_self_assessment": SELF_ASSESSMENT,
                    "progress_marker": {"video_id": "video-0009"},
                },
                ensure_ascii=False,
            ),
        )
        record = get_record(self.db, record_id)
        self.assertEqual(record.student_self_assessment, SELF_ASSESSMENT)

    def test_broken_extra_json_falls_back_to_empty(self):
        """被截断/写坏的 JSON 只影响这一块，不能让详情页整页失败。"""
        self._add_extra_column()
        record_id = add_review(self.db)
        self._set_extra(record_id, "{not valid json")
        record = get_record(self.db, record_id)
        self.assertEqual(record.student_self_assessment, "")

    def test_blank_self_assessment_stays_empty(self):
        """学生没写时后端存空串，教师端据此显示「未填写」。"""
        self._add_extra_column()
        record_id = add_review(self.db)
        self._set_extra(record_id, json.dumps({"student_self_assessment": "   "}))
        record = get_record(self.db, record_id)
        self.assertEqual(record.student_self_assessment, "")
