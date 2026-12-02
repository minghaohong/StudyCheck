# -*- coding: utf-8 -*-
"""SC-43：教师后台难度看板（dashboard/difficulty_views.py）。

分组口径：每条目按主档位（卡数最多的档位，并列 A > B > C，三档全 0 归未分档）
归入 A/B/C/未分档四组；组内按标题排序；空组保留。纯函数单测不用建库；
看板视图用 RequestFactory 直接调（路由未接入，见 plans/REQ-SC43-routes.md）。
"""
from __future__ import annotations

from django.contrib.auth import get_user_model
from django.test import RequestFactory, TestCase

from accounts.models import Profile
from .difficulty_views import DIFFICULTY_ORDER, difficulty_board, dominant_tier, group_entries, summarize_item
from .models import MarkdownLibraryItem


def _entry(title: str, difficulties: dict) -> dict:
    return {"id": 1, "title": title, "difficulties": difficulties}


class DominantTierTests(TestCase):
    def test_tie_prefers_a_then_b(self):
        self.assertEqual(dominant_tier({"A": 2, "B": 2, "C": 1, "ungraded": 0}), "A")
        self.assertEqual(dominant_tier({"A": 0, "B": 2, "C": 2, "ungraded": 0}), "B")
        self.assertEqual(dominant_tier({"A": 0, "B": 0, "C": 3, "ungraded": 5}), "C")

    def test_all_zero_is_ungraded(self):
        self.assertEqual(dominant_tier({"A": 0, "B": 0, "C": 0, "ungraded": 4}), "ungraded")
        self.assertEqual(dominant_tier({}), "ungraded")
        self.assertEqual(dominant_tier(None), "ungraded")


class GroupEntriesTests(TestCase):
    def test_groups_keep_empty_groups_and_sort_by_title(self):
        groups = group_entries([
            _entry("乙课", {"A": 0, "B": 3, "C": 0, "ungraded": 0}),
            _entry("甲课", {"A": 2, "B": 0, "C": 0, "ungraded": 1}),
            _entry("丙课", {"A": 0, "B": 0, "C": 0, "ungraded": 2}),
        ])
        self.assertEqual(list(groups), list(DIFFICULTY_ORDER))
        self.assertEqual([e["title"] for e in groups["A"]], ["甲课"])
        self.assertEqual([e["title"] for e in groups["B"]], ["乙课"])
        self.assertEqual(groups["C"], [])
        self.assertEqual([e["title"] for e in groups["ungraded"]], ["丙课"])


class SummarizeItemTests(TestCase):
    def test_prefers_stored_validation(self):
        item = {
            "pk": 7, "title": "已记汇总", "status": "validated",
            "validation": {"format": "single_card", "cards": 3,
                           "difficulties": {"A": 2, "B": 1, "C": 0, "ungraded": 0}},
            "source_markdown": "", "source_filename": "a.md", "source_sha256": "x" * 64,
            "created_at": None,
        }
        summary = summarize_item(item)
        self.assertEqual(summary["dominant"], "A")
        self.assertEqual(summary["cards"], 3)
        self.assertEqual(summary["difficulties"], {"A": 2, "B": 1, "C": 0, "ungraded": 0})

    def test_falls_back_to_source_markdown_for_old_items(self):
        """老条目 validation 里没有 difficulties：按正文现算。"""
        text = (
            "# 示例课\n\n"
            "- P001 示例视频｜00:00:41｜https://www.bilibili.com/video/BV1sqNb6TEss/\n"
            "  - 题目：写出视频中的一步操作\n"
            "  - 难度：C\n"
        )
        item = {
            "pk": 8, "title": "老条目", "status": "validated",
            "validation": {"format": "single_card", "cards": 1},
            "source_markdown": text, "source_filename": "old.md",
            "source_sha256": "y" * 64, "created_at": None,
        }
        summary = summarize_item(item)
        self.assertEqual(summary["difficulties"], {"A": 0, "B": 0, "C": 1, "ungraded": 0})
        self.assertEqual(summary["dominant"], "C")


class DifficultyBoardViewTests(TestCase):
    def setUp(self):
        users = get_user_model().objects
        self.teacher = users.create_user("md_board_teacher", password="ExamplePass2026!")
        self.teacher.profile.role = Profile.Role.TEACHER
        self.teacher.profile.save(update_fields=["role"])
        self.factory = RequestFactory()

    def _create_item(self, title, difficulties, cards=1):
        import hashlib

        return MarkdownLibraryItem.objects.create(
            title=title, source_filename=f"{title}.md",
            source_sha256=hashlib.sha256(title.encode("utf-8")).hexdigest(),
            source_markdown="# 课\n",
            validation={"ok": True, "cards": cards, "format": "single_card",
                        "difficulties": difficulties},
            created_by=self.teacher,
        )

    def test_board_renders_groups(self):
        self._create_item("甲课·基础", {"A": 2, "B": 0, "C": 0, "ungraded": 0}, cards=2)
        self._create_item("乙课·未分档", {"A": 0, "B": 0, "C": 0, "ungraded": 1}, cards=1)
        request = self.factory.get("/teacher/md-library/difficulty/")
        request.user = self.teacher
        response = difficulty_board(request)
        self.assertEqual(response.status_code, 200)
        html = response.content.decode("utf-8")
        self.assertIn("A 档", html)
        self.assertIn("甲课·基础", html)
        self.assertIn("乙课·未分档", html)
        self.assertIn("未分档", html)
        self.assertIn("共 2 份资料", html)
        self.assertIn("本档暂无资料", html)  # B/C 组为空，空组保留展示
