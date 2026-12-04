# -*- coding: utf-8 -*-
"""L2 闯关 / 顺序解锁后端测试（0.15.0 第一批新增）。

覆盖：开关关闭→全部解锁、开关开启无进度→只放第 1 集、四路 recognized
证据（watched/filled/submitted/baseline）各能解锁下一集、中途开启不丢
进度、重复判定幂等、抖音集按 video_id 认证据、进度不可读时 fail-open、
404/400、教师端上架勾选与开关切换。

学生姓名/学校一律用合成值（测试学生甲/乙、测试学校），不用真实学生信息。
评审库与谱系清单都用临时文件，不碰真实数据。
"""
import hashlib
import json
import sqlite3
import tempfile
from contextlib import closing
from pathlib import Path

from django.utils import timezone

from dashboard.models import LibraryItem, MarkdownLibraryItem
from .tests_library import SCHOOL, STUDENT_A, LibraryTestBase

MD_3 = """# 闯关测试课

- P001 第一集｜00:10:00｜https://www.bilibili.com/video/BV1aa4111111?p=1
- P002 第二集｜00:12:00｜https://www.bilibili.com/video/BV1bb4111111?p=2
- P003 第三集｜00:15:00｜https://www.bilibili.com/video/BV1cc4111111?p=1
"""

MD_DOUYIN = """# 闯关测试课（抖音混排）

- P001 第一集｜00:10:00｜https://www.bilibili.com/video/BV1aa4111111?p=1
- P002 第二集｜00:12:00｜https://www.douyin.com/video/7299999999999999999
- P003 第三集｜00:15:00｜https://www.bilibili.com/video/BV1cc4111111?p=1
"""

URL_1 = "https://www.bilibili.com/video/BV1aa4111111?p=1"
URL_2 = "https://www.bilibili.com/video/BV1bb4111111?p=2"
URL_3 = "https://www.bilibili.com/video/BV1cc4111111?p=1"
URL_DOUYIN = "https://www.douyin.com/video/7299999999999999999"


def _vid(url):
    return hashlib.sha1(url.encode("utf-8")).hexdigest()[:10]


def _make_review_db(path: Path) -> None:
    with closing(sqlite3.connect(path)) as conn:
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
        conn.commit()


def _add_profile(path: Path, items: dict, student_name=STUDENT_A, school=SCHOOL) -> None:
    snapshot = {"progress": {"courses": {"c1": {"markdown_path": "x.md", "items": items}}}}
    with closing(sqlite3.connect(path)) as conn:
        conn.execute(
            "INSERT INTO student_cloud_profiles (student_name, school_name, snapshot_json) VALUES (?, ?, ?)",
            (student_name, school, json.dumps(snapshot, ensure_ascii=False)),
        )
        conn.commit()


def _add_review(path: Path, extra: dict, student_name=STUDENT_A, school=SCHOOL,
                assignment_name="激光作业") -> None:
    with closing(sqlite3.connect(path)) as conn:
        conn.execute(
            """
            INSERT INTO review_results (
                school_name, student_name, assignment_name, assignment_key,
                learning_day_key, learning_day_label, checked_at, score,
                max_score, status, summary, issues_json, updated_at, extra_json
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                school, student_name, assignment_name, "unlock-test",
                "day-1", "第 1 天", "2026-12-03T09:00:00+08:00", 86, 100,
                "passed", "整体完成较好。", "[]", "2026-12-03T09:01:00+08:00",
                json.dumps(extra, ensure_ascii=False),
            ),
        )
        conn.commit()


def _watched_item(url, homework_status="not_started"):
    return {
        "url": url,
        "id": _vid(url),
        "completed": True,
        "watch_summary": {
            "effective_watch_ratio": 0.9,
            "max_position_ratio": 0.95,
            "duration_seconds": 600,
        },
        "homework_status": homework_status,
    }


class UnlocksTests(LibraryTestBase):
    def setUp(self):
        super().setUp()
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.review_db = Path(self.tmp.name) / "review_results.sqlite3"
        _make_review_db(self.review_db)
        self.manifest_path = Path(self.tmp.name) / "personal_episode_lineage.json"
        self._write_manifest([])
        self.md3 = MarkdownLibraryItem.objects.create(
            title="闯关测试课",
            source_filename="unlock-test.md",
            source_sha256="b" * 64,
            source_markdown=MD_3,
            validation={"ok": True, "cards": 3, "format": "single_card"},
            status=MarkdownLibraryItem.Status.APPROVED,
            review_note="抽查 P001/P002/P003 结构通过。",
            created_by=self.teacher,
        )
        self.item3 = LibraryItem.objects.create(
            library_item_id="LIB-20261203-101",
            source_md=self.md3,
            title="闯关测试课",
            course_key="unlock-test-3",
            episode_count=3,
            estimated_hours=1.0,
            difficulty="B",
            audience_text="测试学生",
            default_days=14,
            status=LibraryItem.Status.LISTED,
            published_by=self.teacher,
            published_at=timezone.now(),
        )
        self.md_douyin = MarkdownLibraryItem.objects.create(
            title="闯关测试课（抖音混排）",
            source_filename="unlock-douyin.md",
            source_sha256="c" * 64,
            source_markdown=MD_DOUYIN,
            validation={"ok": True, "cards": 3, "format": "single_card"},
            status=MarkdownLibraryItem.Status.APPROVED,
            review_note="抽查通过。",
            created_by=self.teacher,
        )
        self.item_douyin = LibraryItem.objects.create(
            library_item_id="LIB-20261203-102",
            source_md=self.md_douyin,
            title="闯关测试课（抖音混排）",
            course_key="unlock-test-douyin",
            episode_count=3,
            estimated_hours=1.0,
            difficulty="B",
            audience_text="测试学生",
            default_days=14,
            status=LibraryItem.Status.LISTED,
            published_by=self.teacher,
            published_at=timezone.now(),
        )

    def _write_manifest(self, students):
        self.manifest_path.write_text(
            json.dumps({"schema": 1, "students": students}, ensure_ascii=False),
            encoding="utf-8",
        )

    def _manifest_entry(self, episodes, student_name=STUDENT_A):
        return {
            "lineage_id": "L-TEST-1",
            "student_id": "26-XH-999",
            "name": student_name,
            "school": SCHOOL,
            "group": "计算机学习小组",
            "episodes": episodes,
            "target_count": len(episodes),
            "baseline_count": 0,
            "sheet_baseline_credit": {"count": 0},
            "basis": "none",
            "candidate_status": "",
            "issues": [],
        }

    def _unlocks(self, library_item_id, student_id=STUDENT_A, school=SCHOOL):
        with self.settings(
            REVIEW_DATABASE_PATH=self.review_db,
            PERSONAL_LINEAGE_MANIFEST_PATH=self.manifest_path,
        ):
            return self.client.get(
                "/api/library/%s/unlocks/" % library_item_id,
                {"student_id": student_id, "school_name": school},
            )

    def _enable(self, item):
        item.sequential_unlock = True
        item.save(update_fields=["sequential_unlock"])

    # -- 开关 ---------------------------------------------------------------
    def test_switch_off_all_unlocked(self):
        response = self._unlocks(self.item3.library_item_id)
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertFalse(data["sequential_unlock"])
        self.assertTrue(data["progress_available"])
        self.assertEqual(data["episode_count"], 3)
        self.assertEqual([ep["locked"] for ep in data["episodes"]], [False, False, False])
        self.assertEqual(data["unlocked_count"], 3)

    def test_switch_on_no_progress_locks_after_first(self):
        self._enable(self.item3)
        response = self._unlocks(self.item3.library_item_id)
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertTrue(data["sequential_unlock"])
        self.assertEqual([ep["locked"] for ep in data["episodes"]], [False, True, True])
        self.assertEqual(data["episodes"][1]["unlock_reason"], "完成第 1 集后解锁")
        self.assertEqual(data["episodes"][2]["unlock_reason"], "完成第 2 集后解锁")
        self.assertEqual(data["unlocked_count"], 1)

    # -- 四路证据 ------------------------------------------------------------
    def test_watched_first_unlocks_second(self):
        self._enable(self.item3)
        _add_profile(self.review_db, {_vid(URL_1): _watched_item(URL_1)})
        data = self._unlocks(self.item3.library_item_id).json()
        self.assertEqual(data["episodes"][0]["evidence"], ["watched"])
        self.assertTrue(data["episodes"][0]["completed"])
        self.assertEqual([ep["locked"] for ep in data["episodes"]], [False, False, True])
        self.assertEqual(data["unlocked_count"], 2)

    def test_filled_first_unlocks_second(self):
        self._enable(self.item3)
        item = _watched_item(URL_1)
        item["completed"] = False
        item["watch_summary"] = {"effective_watch_ratio": 0.1, "max_position_ratio": 0.1}
        item["homework_status"] = "completed"
        _add_profile(self.review_db, {_vid(URL_1): item})
        data = self._unlocks(self.item3.library_item_id).json()
        self.assertEqual(data["episodes"][0]["evidence"], ["filled"])
        self.assertEqual([ep["locked"] for ep in data["episodes"]], [False, False, True])

    def test_submitted_first_unlocks_second(self):
        self._enable(self.item3)
        _add_review(self.review_db, {
            "answer_window_evidence": [{"video_id": _vid(URL_1), "video_url": URL_1}],
        })
        data = self._unlocks(self.item3.library_item_id).json()
        self.assertEqual(data["episodes"][0]["evidence"], ["submitted"])
        self.assertEqual([ep["locked"] for ep in data["episodes"]], [False, False, True])

    def test_baseline_first_unlocks_second(self):
        self._enable(self.item3)
        self._write_manifest([self._manifest_entry([
            {"key": "BV1aa4111111:P1", "url": URL_1, "baseline_source": "student_report"},
            {"key": "BV1bb4111111:P2", "url": URL_2},
            {"key": "BV1cc4111111:P1", "url": URL_3},
        ])])
        data = self._unlocks(self.item3.library_item_id).json()
        self.assertEqual(data["episodes"][0]["evidence"], ["baseline"])
        self.assertEqual([ep["locked"] for ep in data["episodes"]], [False, False, True])

    def test_watch_below_threshold_does_not_unlock(self):
        self._enable(self.item3)
        item = _watched_item(URL_1)
        item["watch_summary"] = {"effective_watch_ratio": 0.5, "max_position_ratio": 0.95}
        _add_profile(self.review_db, {_vid(URL_1): item})
        data = self._unlocks(self.item3.library_item_id).json()
        self.assertEqual(data["episodes"][0]["evidence"], [])
        self.assertEqual([ep["locked"] for ep in data["episodes"]], [False, True, True])

    # -- 中途开启 / 幂等 / 抖音 ----------------------------------------------
    def test_mid_course_enable_keeps_progress(self):
        _add_profile(self.review_db, {
            _vid(URL_1): _watched_item(URL_1),
            _vid(URL_2): _watched_item(URL_2),
        })
        before = self._unlocks(self.item3.library_item_id).json()
        self.assertEqual([ep["completed"] for ep in before["episodes"]], [True, True, False])
        self.assertEqual([ep["locked"] for ep in before["episodes"]], [False, False, False])
        self._enable(self.item3)
        after = self._unlocks(self.item3.library_item_id).json()
        self.assertEqual([ep["completed"] for ep in after["episodes"]], [True, True, False])
        self.assertEqual([ep["locked"] for ep in after["episodes"]], [False, False, False])
        self.assertEqual(after["unlocked_count"], 3)

    def test_repeat_call_is_idempotent(self):
        self._enable(self.item3)
        first = self._unlocks(self.item3.library_item_id).json()
        second = self._unlocks(self.item3.library_item_id).json()
        self.assertEqual(first, second)

    def test_douyin_episode_watch_unlocks_next(self):
        self._enable(self.item_douyin)
        data = self._unlocks(self.item_douyin.library_item_id).json()
        self.assertIsNone(data["episodes"][1]["video_key"])
        self.assertEqual(data["episodes"][1]["video_id"], _vid(URL_DOUYIN))
        self.assertEqual([ep["locked"] for ep in data["episodes"]], [False, True, True])
        _add_profile(self.review_db, {_vid(URL_1): _watched_item(URL_1)})
        data = self._unlocks(self.item_douyin.library_item_id).json()
        self.assertEqual([ep["locked"] for ep in data["episodes"]], [False, False, True])
        _add_profile(self.review_db, {
            _vid(URL_1): _watched_item(URL_1),
            _vid(URL_DOUYIN): _watched_item(URL_DOUYIN),
        })
        data = self._unlocks(self.item_douyin.library_item_id).json()
        self.assertEqual(data["episodes"][1]["evidence"], ["watched"])
        self.assertEqual([ep["locked"] for ep in data["episodes"]], [False, False, False])

    # -- 进度不可读 / 异常 ----------------------------------------------------
    def test_progress_unavailable_fails_open(self):
        self._enable(self.item3)
        missing_manifest = Path(self.tmp.name) / "no-such-manifest.json"
        missing_db = Path(self.tmp.name) / "no-such-review.sqlite3"
        with self.settings(
            REVIEW_DATABASE_PATH=missing_db,
            PERSONAL_LINEAGE_MANIFEST_PATH=missing_manifest,
        ):
            data = self.client.get(
                "/api/library/%s/unlocks/" % self.item3.library_item_id,
                {"student_id": STUDENT_A, "school_name": SCHOOL},
            ).json()
        self.assertFalse(data["progress_available"])
        self.assertEqual([ep["locked"] for ep in data["episodes"]], [False, False, False])
        # 清单在、评审库不在：同样 fail-open。
        with self.settings(
            REVIEW_DATABASE_PATH=missing_db,
            PERSONAL_LINEAGE_MANIFEST_PATH=self.manifest_path,
        ):
            data = self.client.get(
                "/api/library/%s/unlocks/" % self.item3.library_item_id,
                {"student_id": STUDENT_A, "school_name": SCHOOL},
            ).json()
        self.assertFalse(data["progress_available"])
        self.assertEqual([ep["locked"] for ep in data["episodes"]], [False, False, False])

    def test_unlocks_404_for_unknown_and_delisted(self):
        self.assertEqual(self._unlocks("LIB-20261203-999").status_code, 404)
        self.item3.status = LibraryItem.Status.DELISTED
        self.item3.save(update_fields=["status"])
        self.assertEqual(self._unlocks(self.item3.library_item_id).status_code, 404)

    def test_unlocks_400_without_student_id(self):
        with self.settings(
            REVIEW_DATABASE_PATH=self.review_db,
            PERSONAL_LINEAGE_MANIFEST_PATH=self.manifest_path,
        ):
            response = self.client.get(
                "/api/library/%s/unlocks/" % self.item3.library_item_id,
                {"school_name": SCHOOL},
            )
        self.assertEqual(response.status_code, 400)


class UnlockAdminTests(LibraryTestBase):
    def test_create_with_checkbox_enables_sequential(self):
        self.client.force_login(self.teacher)
        response = self.client.post("/teacher/library/", {
            "action": "create",
            "source_md_id": self.md_item.pk,
            "title": "闯关包",
            "course_key": "unlock-admin-create",
            "episode_count": 2,
            "estimated_hours": 1,
            "difficulty": "B",
            "default_days": 14,
            "max_active_claims": 3,
            "sequential_unlock": "on",
        })
        self.assertEqual(response.status_code, 302)
        item = LibraryItem.objects.get(course_key="unlock-admin-create")
        self.assertTrue(item.sequential_unlock)

    def test_toggle_unlock_flips_flag(self):
        self.client.force_login(self.teacher)
        self.assertFalse(self.item.sequential_unlock)
        response = self.client.post("/teacher/library/", {
            "action": "toggle_unlock",
            "item_id": self.item.pk,
        })
        self.assertEqual(response.status_code, 302)
        self.item.refresh_from_db()
        self.assertTrue(self.item.sequential_unlock)
        self.client.post("/teacher/library/", {
            "action": "toggle_unlock",
            "item_id": self.item.pk,
        })
        self.item.refresh_from_db()
        self.assertFalse(self.item.sequential_unlock)


class UnlocksExistingApiUntouchedTests(LibraryTestBase):
    """回归哨兵：现有接口的响应形状不受新字段/新路由影响。"""

    def test_library_list_response_has_no_sequential_field(self):
        response = self.client.get("/api/library/", {
            "student_id": STUDENT_A, "school_name": SCHOOL,
        })
        self.assertEqual(response.status_code, 200)
        items = response.json()["items"]
        self.assertEqual(len(items), 1)
        self.assertNotIn("sequential_unlock", items[0])

    def test_library_detail_response_has_no_sequential_field(self):
        response = self.client.get(self.detail_url, {
            "student_id": STUDENT_A, "school_name": SCHOOL,
        })
        self.assertEqual(response.status_code, 200)
        self.assertNotIn("sequential_unlock", response.json())
