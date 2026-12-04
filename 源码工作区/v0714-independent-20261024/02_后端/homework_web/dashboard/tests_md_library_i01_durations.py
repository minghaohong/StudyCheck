import base64
import json

from django.test import TestCase

from .md_library import _duration_text_to_seconds, validate_markdown


def _md(duration_text: str, seconds: int) -> str:
    """一卡控样：卡行时长 ``duration_text``，评分块秒数 ``seconds``。"""
    payload = {
        "schema": "STUDYCHECK_EVAL_V1", "task_id": "T001",
        "video_duration_seconds": seconds, "watch_required_seconds": seconds,
        "answer_window_minutes": 20, "total": 10,
        "questions": [{"id": "Q1", "question": "写出视频中的一步操作", "reference_answer": "能复述一步真实操作",
                       "points": 10, "rubric": [{"point": "准确", "score": 10}]}],
    }
    encoded = base64.urlsafe_b64encode(json.dumps(payload, ensure_ascii=False).encode()).decode().rstrip("=")
    return ("# 示例课\n\n### Day01｜第1天\n"
            f"- P001 示例视频｜{duration_text}｜https://www.bilibili.com/video/BV1sqNb6TEss/\n"
            "  - 题目：写出视频中的一步操作\n"
            f"<!--STUDYCHECK_EVAL_V1:{encoded}-->\n")


class DurationTextTests(TestCase):
    def test_hh_mm_ss_and_m_ss(self):
        self.assertEqual(_duration_text_to_seconds("00:00:41"), 41)
        self.assertEqual(_duration_text_to_seconds("00:41"), 41)
        self.assertEqual(_duration_text_to_seconds("6:29"), 389)
        self.assertEqual(_duration_text_to_seconds("02:53"), 173)
        self.assertEqual(_duration_text_to_seconds("01:04:06"), 3846)
        self.assertEqual(_duration_text_to_seconds("1:2:3"), 3723)

    def test_minutes_or_seconds_at_or_over_60_is_illegal(self):
        # QB-U05/U06 实测：后端旧口径把 00:64:06 算成 3846s，前端却按 0 算，
        # 两边对不上，必须拦下来改 MD。
        self.assertIsNone(_duration_text_to_seconds("00:64:06"))
        self.assertIsNone(_duration_text_to_seconds("00:00:60"))
        self.assertIsNone(_duration_text_to_seconds("00:60:00"))
        self.assertIsNone(_duration_text_to_seconds("60:00"))

    def test_malformed_returns_none(self):
        self.assertIsNone(_duration_text_to_seconds(""))
        self.assertIsNone(_duration_text_to_seconds("abc"))
        self.assertIsNone(_duration_text_to_seconds("00:00:41:00"))
        self.assertIsNone(_duration_text_to_seconds("00:-1:00"))


class ValidateMarkdownDurationTests(TestCase):
    def test_hh_mm_ss_still_passes(self):
        self.assertTrue(validate_markdown(_md("00:00:41", 41))["ok"])

    def test_m_ss_passes_when_eval_seconds_match(self):
        # 激光/C++Qt 的写法：前端解析器早认 M:SS，后端旧校验器只认 HH:MM:SS
        # 是校验器错、不是 MD 错；补丁后应通过。
        self.assertTrue(validate_markdown(_md("00:41", 41))["ok"])
        self.assertTrue(validate_markdown(_md("6:29", 389))["ok"])

    def test_m_ss_mismatch_still_rejected(self):
        result = validate_markdown(_md("00:41", 1200))
        self.assertFalse(result["ok"])
        self.assertTrue(any("片长与观看门槛不一致" in p for p in result["problems"]))

    def test_minutes_over_60_rejected_with_readable_reason(self):
        result = validate_markdown(_md("00:64:06", 3846))
        self.assertFalse(result["ok"])
        self.assertTrue(any("时长格式非法" in p for p in result["problems"]))
