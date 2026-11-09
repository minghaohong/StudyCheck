import hashlib
import sqlite3
import sys
import tempfile
from contextlib import closing
from pathlib import Path

from django.conf import settings
from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from accounts.models import Profile
from dashboard.models import TeacherFeedback


def _ensure_receiver_importable() -> None:
    receiver_dir = Path(settings.BASE_DIR).parent / "receiver"
    if str(receiver_dir) not in sys.path:
        sys.path.insert(0, str(receiver_dir))


_ensure_receiver_importable()
from receiver_server import init_db  # noqa: E402


def insert_review(
    path: Path,
    *,
    school_name: str = "A学校",
    class_name: str = "一班",
    student_name: str = "张三",
    student_id: str = "stu-001",
    assignment_name: str = "光学作业",
    assignment_key: str = "optics-01",
    learning_day_key: str = "day-1",
    learning_day_label: str = "第 1 天",
    checked_at: str = "2026-08-20T09:00:00+08:00",
    updated_at: str = "2026-08-20T09:01:00+08:00",
    score: float = 80,
    max_score: float = 100,
    status: str = "passed",
    summary: str = "完成",
) -> int:
    with closing(sqlite3.connect(path)) as conn:
        cursor = conn.execute(
            """
            INSERT INTO review_results (
                upload_id, source, schema_version, batch_id, class_name, school_name,
                assignment_name, assignment_key, learning_day_key, learning_day_label,
                checked_at, student_id, student_name, score, max_score, status, summary,
                issues_json, extra_json, raw_result_json, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, '[]', '{}', '{}', ?, ?)
            """,
            (
                "up-test", "desktop", "1.0", "batch-1", class_name, school_name,
                assignment_name, assignment_key, learning_day_key, learning_day_label,
                checked_at, student_id, student_name, score, max_score, status, summary,
                updated_at, updated_at,
            ),
        )
        conn.commit()
        return int(cursor.lastrowid)


def insert_submission(
    path: Path,
    *,
    review_result_id: int,
    school_name: str = "A学校",
    assignment_key: str = "optics-01",
    learning_day_key: str = "day-1",
    student_id: str = "stu-001",
    student_name: str = "张三",
    version: int = 1,
    submission_id: str = "sub-001",
    status: str = "received",
) -> None:
    with closing(sqlite3.connect(path)) as conn:
        conn.execute(
            """
            INSERT INTO submissions (
                submission_id, school_name, assignment_key, learning_day_key,
                student_id, student_name, content_sha256, version, parent_submission_id,
                status, upload_id, review_result_id, received_at, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                submission_id, school_name, assignment_key, learning_day_key,
                student_id, student_name, "deadbeef", version, None,
                status, "up-test", review_result_id, "2026-08-20T09:00:00+08:00",
                "2026-08-20T09:00:00+08:00",
            ),
        )
        conn.commit()


def lenient_review_table(path: Path) -> None:
    """重建无 UNIQUE 约束的 review_results（测试专用，沿用 dashboard/tests.py 的宽松表结构）。

    生产库该表带 UNIQUE(school_name, assignment_key, learning_day_key, student_name)，
    重提交走 ON CONFLICT 更新；此处放开约束以便注入同键多行，验证 LATEST_RECORD_CONDITION
    的防御式去重逻辑。列仍保留 student_id / class_name 以覆盖新列探测分支。
    """
    with closing(sqlite3.connect(path)) as conn:
        conn.execute("DROP TABLE IF EXISTS review_results")
        conn.execute(
            """
            CREATE TABLE review_results (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                upload_id TEXT NOT NULL,
                source TEXT NOT NULL,
                schema_version TEXT NOT NULL,
                batch_id TEXT NOT NULL,
                class_name TEXT NOT NULL DEFAULT '',
                school_name TEXT NOT NULL DEFAULT '',
                assignment_name TEXT NOT NULL,
                assignment_id TEXT,
                assignment_key TEXT NOT NULL DEFAULT '',
                learning_day_key TEXT NOT NULL DEFAULT '',
                learning_day_label TEXT NOT NULL DEFAULT '',
                learning_day_index INTEGER NOT NULL DEFAULT 0,
                learning_total_days INTEGER NOT NULL DEFAULT 0,
                is_final_learning_day INTEGER NOT NULL DEFAULT 0,
                checked_at TEXT NOT NULL,
                task_start_date TEXT,
                task_end_date TEXT,
                source_ip TEXT,
                student_id TEXT NOT NULL,
                student_name TEXT NOT NULL,
                score REAL NOT NULL,
                max_score REAL NOT NULL,
                status TEXT NOT NULL,
                summary TEXT,
                issues_json TEXT NOT NULL,
                extra_json TEXT NOT NULL,
                raw_result_json TEXT NOT NULL,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """
        )
        conn.commit()


class GradeStatisticsTestBase(TestCase):
    def setUp(self):
        super().setUp()
        self.temp_dir = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(self.temp_dir.cleanup)
        self.db_path = Path(self.temp_dir.name) / "review_results.db"
        init_db(self.db_path)
        lenient_review_table(self.db_path)
        self.settings_ctx = self.settings(REVIEW_DATABASE_PATH=self.db_path)
        self.settings_ctx.enable()
        self.addCleanup(self.settings_ctx.disable)

        User = get_user_model()
        self.student = User.objects.create_user("gs_student", password="ExamplePass2026!")
        self.student.profile.school_name = "A学校"
        self.student.profile.student_name = "张三"
        self.student.profile.save(update_fields=("school_name", "student_name"))

        self.teacher = User.objects.create_user("gs_teacher", password="ExamplePass2026!")
        self.teacher.profile.role = Profile.Role.TEACHER
        self.teacher.profile.school_name = "A学校"
        self.teacher.profile.save(update_fields=("role", "school_name"))

        self.admin = User.objects.create_user("gs_admin", password="ExamplePass2026!", is_staff=True)

    # helpers -------------------------------------------------------------
    def make_scenario(self):
        """张三 optics-01 最新版通过 80；李四 code-01 通过 90；B学校王五 optics-01 通过 70。"""
        self.zhangsan_v2 = insert_review(
            self.db_path, student_name="张三", student_id="stu-001",
            assignment_name="光学作业", assignment_key="optics-01",
            score=80, status="passed", updated_at="2026-08-20T10:01:00+08:00",
        )
        # 张三 optics-01 的更早一次提交（同一学生同一作业，应被去重）
        insert_review(
            self.db_path, student_name="张三", student_id="stu-001",
            assignment_name="光学作业", assignment_key="optics-01",
            score=60, status="failed", updated_at="2026-08-20T09:01:00+08:00",
        )
        insert_submission(self.db_path, review_result_id=self.zhangsan_v2, version=2, submission_id="sub-zhang-v2")
        insert_submission(self.db_path, review_result_id=self.zhangsan_v2, version=1, submission_id="sub-zhang-v1")

        self.lisi = insert_review(
            self.db_path, student_name="李四", student_id="stu-002",
            assignment_name="编程作业", assignment_key="code-01",
            score=90, status="passed", updated_at="2026-08-21T09:01:00+08:00",
        )
        insert_submission(self.db_path, review_result_id=self.lisi, version=1, submission_id="sub-li")

        self.wangwu = insert_review(
            self.db_path, school_name="B学校", class_name="二班",
            student_name="王五", student_id="stu-003",
            assignment_name="光学作业", assignment_key="optics-01",
            score=70, status="passed", updated_at="2026-08-22T09:01:00+08:00",
        )


class GradeStatisticsAccessTests(GradeStatisticsTestBase):
    def test_student_cannot_open_page_or_export(self):
        self.client.force_login(self.student)
        self.assertEqual(self.client.get(reverse("statistics:statistics")).status_code, 403)
        self.assertEqual(self.client.get(reverse("statistics:statistics-export")).status_code, 403)

    def test_anonymous_is_redirected_to_login(self):
        response = self.client.get(reverse("statistics:statistics"))
        self.assertRedirects(response, f'{reverse("login")}?next={reverse("statistics:statistics")}')

    def test_teacher_only_sees_own_school(self):
        self.make_scenario()
        self.client.force_login(self.teacher)
        response = self.client.get(reverse("statistics:statistics"))
        self.assertEqual(response.status_code, 200)
        content = response.content.decode("utf-8")
        self.assertIn("张三", content)
        self.assertIn("李四", content)   # 同属 A学校
        self.assertNotIn("王五", content)  # B学校被学校范围拦截

    def test_admin_sees_all_schools(self):
        self.make_scenario()
        self.client.force_login(self.admin)
        response = self.client.get(reverse("statistics:statistics"))
        content = response.content.decode("utf-8")
        self.assertIn("张三", content)
        self.assertIn("王五", content)


class GradeStatisticsLogicTests(GradeStatisticsTestBase):
    def test_latest_version_is_deduped(self):
        from grade_statistics import services
        self.make_scenario()
        summary = services.build_summary(self.db_path, services.parse_filters({"school": "A学校"}))
        # 张三 optics-01 有两条历史，只算最新一条；A学校共张三+李四=2 条提交
        self.assertEqual(summary.submitted_count, 2)
        self.assertEqual(summary.passed_count, 2)

    def test_version_distribution_and_average(self):
        from grade_statistics import services
        self.make_scenario()
        summary = services.build_summary(self.db_path, services.parse_filters({"school": "A学校"}))
        # 张三最新版版本号=2；李四=1
        self.assertEqual(dict(summary.version_distribution), {1: 1, 2: 1})
        # 平均分 (80+90)/2 = 85
        self.assertEqual(summary.average_score, 85.0)

    def test_not_submitted_count(self):
        from grade_statistics import services
        self.make_scenario()
        # 名册 = A学校 张三,李四 (B学校王五不进入A学校名册)
        # 筛选作业=光学作业(optics-01)：已提交仅张三；名册2人 -> 未交1
        filters = services.parse_filters({"school": "A学校", "assignment": "光学"})
        summary = services.build_summary(self.db_path, filters)
        self.assertEqual(summary.submitted_count, 1)
        self.assertEqual(summary.roster_count, 2)
        self.assertEqual(summary.not_submitted_count, 1)

    def test_teacher_feedback_overrides_final_conclusion(self):
        from grade_statistics import services
        self.make_scenario()
        filters = services.parse_filters({"school": "A学校", "assignment": "光学"})
        before = services.build_summary(self.db_path, filters)
        self.assertEqual(before.passed_count, 1)
        self.assertEqual(before.returned_count, 0)

        TeacherFeedback.objects.create(
            review_record_id=self.zhangsan_v2,
            school_name="A学校", student_name="张三", assignment_name="光学作业",
            decision=TeacherFeedback.Decision.RETURNED,
            comment="请补充计算过程", reviewer=self.teacher,
        )
        after = services.build_summary(self.db_path, filters)
        self.assertEqual(after.passed_count, 0)
        self.assertEqual(after.returned_count, 1)

    def test_readonly_does_not_modify_database_file(self):
        from grade_statistics import services
        self.make_scenario()
        before = hashlib.sha256(self.db_path.read_bytes()).hexdigest()
        services.build_summary(self.db_path, services.parse_filters({}))
        services.iter_enriched_rows(self.db_path, services.parse_filters({}))
        after = hashlib.sha256(self.db_path.read_bytes()).hexdigest()
        self.assertEqual(after, before)


class GradeStatisticsPageAndExportTests(GradeStatisticsTestBase):
    def test_filter_applies_to_page_and_export(self):
        self.make_scenario()
        self.client.force_login(self.teacher)
        params = {"assignment": "光学"}
        page = self.client.get(reverse("statistics:statistics"), params)
        self.assertContains(page, "张三")
        self.assertNotContains(page, "李四")  # 李四是编程作业

        export = self.client.get(reverse("statistics:statistics-export"), params)
        body = b"".join(export.streaming_content).decode("utf-8")
        self.assertIn("张三", body)
        self.assertNotIn("李四", body)

    def test_csv_has_bom_columns_chinese_and_injection_escape(self):
        insert_review(self.db_path, student_name="=SUM(A1:A2)", student_id="stu-evil",
                      assignment_name="光学作业", assignment_key="optics-01")
        self.client.force_login(self.teacher)
        export = self.client.get(reverse("statistics:statistics-export"))
        raw = b"".join(export.streaming_content)
        # UTF-8 BOM
        self.assertTrue(raw.startswith(b"\xef\xbb\xbf"))
        text = raw.decode("utf-8")
        for header in ("学校", "班级", "学生编号", "姓名", "作业", "提交版本", "提交时间", "AI 分数", "AI 状态", "教师结论", "教师反馈"):
            self.assertIn(header, text)
        # 公式注入转义：= 开头被加单引号前缀
        self.assertIn("'=SUM(A1:A2)", text)

    def test_export_is_streaming(self):
        self.make_scenario()
        self.client.force_login(self.teacher)
        response = self.client.get(reverse("statistics:statistics-export"))
        self.assertEqual(response["Content-Type"], "text/csv; charset=utf-8")
        self.assertIn("attachment", response["Content-Disposition"])

    def test_teacher_dashboard_links_to_statistics(self):
        self.client.force_login(self.teacher)
        response = self.client.get(reverse("teacher-dashboard"))
        self.assertContains(response, reverse("statistics:statistics"))
