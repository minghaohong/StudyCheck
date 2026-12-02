import json
import hashlib
from pathlib import Path
from tempfile import TemporaryDirectory

from django.test import SimpleTestCase

from .homework_baseline import build_homework_tracking, load_homework_baseline


class HomeworkBaselineTest(SimpleTestCase):
    def baseline(self):
        return {
            "schema": 1,
            "source_file": "进度统计.xlsx",
            "increment_cutoff_at": "2026-11-06T15:14:31+00:00",
            "students": [{
                "school_name": "广州新华学院", "student_name": "测试学生",
                "video_total": 10, "video_progress": 4, "assignment_progress": 3,
                "assignment_progress_source": "workbook_value",
            }],
        }

    def test_load_validates_and_reads_baseline(self):
        with TemporaryDirectory() as folder:
            path = Path(folder) / "baseline.json"
            path.write_text(json.dumps(self.baseline(), ensure_ascii=False), encoding="utf-8")
            self.assertEqual(load_homework_baseline(path)["students"][0]["assignment_progress"], 3)

    def test_new_distinct_homework_adds_one_and_retry_is_deduped(self):
        reviews = [
            {"id": 1, "school_name": "广州新华学院", "student_name": "测试学生",
             "assignment_name": "26-XH-999_测试学生_逐集个人作业", "checked_at": "2026-11-06T15:20:00+00:00",
             "extra_json": json.dumps({"progress_marker": {"video_id": "video-4"}})},
            {"id": 2, "school_name": "广州新华学院", "student_name": "测试学生",
             "assignment_name": "26-XH-999_测试学生_逐集个人作业", "checked_at": "2026-11-06T15:30:00+00:00",
             "extra_json": json.dumps({"progress_marker": {"video_id": "video-4"}})},
            {"id": 3, "school_name": "广州新华学院", "student_name": "测试学生",
             "assignment_name": "26-XH-999_测试学生_逐集个人作业", "checked_at": "2026-11-06T15:40:00+00:00",
             "extra_json": json.dumps({"progress_marker": {"video_id": "video-5"}})},
        ]
        row = build_homework_tracking(self.baseline(), reviews)["students"][0]
        self.assertEqual(row["new_assignment_count"], 2)
        self.assertEqual(row["current_assignment_progress"], 5)

    def test_pack_assignments_also_count(self):
        """光学包「…_逐集作业_学生版」与 Codex 周包「…逐视频作业_学生版」也要计入。

        2026-11-09 前只认「逐集个人作业」，这两个包能提交却一条都不进个人进度。
        """
        reviews = [
            {"id": 1, "school_name": "广州新华学院", "student_name": "测试学生",
             "assignment_name": "01_光学路线B_逐集作业_学生版", "checked_at": "2026-11-06T15:20:00+00:00",
             "extra_json": json.dumps({"progress_marker": {"video_id": "opt-1"}})},
            {"id": 2, "school_name": "广州新华学院", "student_name": "测试学生",
             "assignment_name": "第2周_Codex产品经理逐视频作业_学生版", "checked_at": "2026-11-06T15:30:00+00:00",
             "extra_json": json.dumps({"progress_marker": {"video_id": "pm-1"}})},
        ]
        row = build_homework_tracking(self.baseline(), reviews)["students"][0]
        self.assertEqual(row["new_assignment_count"], 2)

    def test_assignment_without_episode_hint_but_with_marker_counts(self):
        """作业名不含「逐集」时，只要带进度标记（学到第几张）也计入。"""
        reviews = [{"id": 1, "school_name": "广州新华学院", "student_name": "测试学生",
                    "assignment_name": "26-FD-003_吴金镇_逐集个人作业_续学版",
                    "checked_at": "2026-11-06T15:20:00+00:00",
                    "extra_json": json.dumps({"progress_marker": {"video_id": "v-1"}})}]
        row = build_homework_tracking(self.baseline(), reviews)["students"][0]
        self.assertEqual(row["new_assignment_count"], 1)

    def test_unrelated_assignment_still_ignored(self):
        reviews = [{"id": 1, "school_name": "广州新华学院", "student_name": "测试学生",
                    "assignment_name": "StudyCheck_自检任务_导入自查提交_20261024",
                    "checked_at": "2026-11-06T15:20:00+00:00", "extra_json": "{}"}]
        row = build_homework_tracking(self.baseline(), reviews)["students"][0]
        self.assertEqual(row["new_assignment_count"], 0)

    def test_rows_at_or_before_cutoff_do_not_increment(self):
        reviews = [{"id": 1, "school_name": "广州新华学院", "student_name": "测试学生",
                    "assignment_name": "逐集个人作业", "checked_at": "2026-11-06T15:14:31+00:00",
                    "extra_json": "{}"}]
        row = build_homework_tracking(self.baseline(), reviews)["students"][0]
        self.assertEqual(row["new_assignment_count"], 0)
        self.assertEqual(row["current_assignment_progress"], 3)

    def test_batch_submission_counts_every_card_and_retry_does_not_repeat(self):
        evidence = [{"video_id": key} for key in ("video-4", "video-5", "video-6", "video-7")]
        reviews = [
            {"id": 10, "school_name": "广州新华学院", "student_name": "测试学生",
             "assignment_name": "逐集个人作业", "checked_at": "2026-11-06T15:20:00+00:00",
             "extra_json": json.dumps({"answer_window_evidence": evidence,
                                       "progress_marker": {"video_id": "video-7", "submitted_card_count": 4}})},
            {"id": 11, "school_name": "广州新华学院", "student_name": "测试学生",
             "assignment_name": "逐集个人作业", "checked_at": "2026-11-06T15:30:00+00:00",
             "extra_json": json.dumps({"answer_window_evidence": evidence,
                                       "progress_marker": {"video_id": "video-7", "submitted_card_count": 4}})},
        ]
        row = build_homework_tracking(self.baseline(), reviews)["students"][0]
        self.assertEqual(row["new_assignment_count"], 4)
        self.assertEqual(row["current_assignment_progress"], 7)

    def test_same_bilibili_episode_across_md_url_variants_counts_once(self):
        first = "https://www.bilibili.com/video/BV1ABC?p=2"
        second = "https://www.bilibili.com/video/BV1ABC/?p=2"
        reviews = []
        for index, url in enumerate((first, second), 1):
            video_id = hashlib.sha1(url.encode()).hexdigest()[:10]
            reviews.append({
                "id": index, "school_name": "广州新华学院", "student_name": "测试学生",
                "assignment_name": "逐视频作业", "checked_at": f"2026-11-06T15:{20+index}:00+00:00",
                "extra_json": json.dumps({"answer_window_evidence": [
                    {"video_id": video_id, "video_url": url}]})})
        row = build_homework_tracking(self.baseline(), reviews)["students"][0]
        self.assertEqual(row["new_assignment_count"], 1)

    def test_unverified_episode_url_does_not_merge_distinct_local_ids(self):
        url = "https://www.bilibili.com/video/BV1ABC?p=2"
        reviews = []
        for index, video_id in enumerate(("old-1", "old-2"), 1):
            reviews.append({
                "id": index, "school_name": "广州新华学院", "student_name": "测试学生",
                "assignment_name": "逐视频作业", "checked_at": f"2026-11-06T15:{20+index}:00+00:00",
                "extra_json": json.dumps({"answer_window_evidence": [
                    {"video_id": video_id, "video_url": url}]})})
        row = build_homework_tracking(self.baseline(), reviews)["students"][0]
        self.assertEqual(row["new_assignment_count"], 2)

    def test_legacy_batch_uses_contiguous_episode_range(self):
        reviews = [{"id": 20, "school_name": "广州新华学院", "student_name": "测试学生",
                    "assignment_name": "逐集个人作业", "checked_at": "2026-11-06T15:20:00+00:00",
                    "extra_json": json.dumps({"progress_marker": {
                        "video_id": "video-7", "submitted_episode": 7,
                        "total_episodes": 10, "submitted_card_count": 4,
                    }})}]
        row = build_homework_tracking(self.baseline(), reviews)["students"][0]
        self.assertEqual(row["new_assignment_count"], 4)
