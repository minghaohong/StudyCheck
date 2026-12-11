"""S4 测试：今日看板缓存（重算 1 次、取回 deepcopy、不污染缓存）。"""
from unittest import mock

from django.test import TestCase

from dashboard.today_board import _cached_boards_for


class TodayBoardCacheTests(TestCase):
    def test_cached_once_and_isolated(self):
        payload = {"boards": [{"school": "S", "students": ["甲"]}], "reference": "2026-12-10"}
        with mock.patch("dashboard.today_board.boards_for", return_value=payload) as stub:
            first = _cached_boards_for(None)
            second = _cached_boards_for(None)
            self.assertEqual(stub.call_count, 1)
            self.assertEqual(first, payload)
            first["boards"][0]["students"].append("乙")
            self.assertEqual(second["boards"][0]["students"], ["甲"])
