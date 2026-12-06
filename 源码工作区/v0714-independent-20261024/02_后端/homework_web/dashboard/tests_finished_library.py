# -*- coding: utf-8 -*-
"""成品库（0.15.0）测试：列表/搜索/渲染/权限。

学生姓名/学校一律用合成值（测试学生甲/乙、测试学校/另一学校），不用
真实学生信息。评审库用 TemporaryReviewDatabaseMixin 的临时库，不碰
真实数据。基类自带最小 setup，不跨文件 import 测试基类。
"""
import base64
import json
from datetime import timedelta

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from accounts.models import DeviceToken, Profile
from dashboard.finished_library import _render_markdown_html
from dashboard.models import (
    Assignment,
    ClaimRecord,
    LibraryItem,
    MarkdownLibraryItem,
)
from .tests import TemporaryReviewDatabaseMixin

SCHOOL = "测试学校"
OTHER_SCHOOL = "另一学校"
STUDENT_A = "测试学生甲"
STUDENT_B = "测试学生乙"


def _eval_block(question, answer):
    payload = {
        "schema": "STUDYCHECK_EVAL_V1",
        "total": 10,
        "video_duration_seconds": 600,
        "watch_required_seconds": 600,
        "questions": [
            {"question": question, "reference_answer": answer, "points": 10, "rubric": [{"score": 10}]}
        ],
    }
    raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    return "<!--STUDYCHECK_EVAL_V1:{}-->".format(base64.urlsafe_b64encode(raw).decode("ascii").rstrip("="))


EVAL_BLOCK = _eval_block("第一集的题目是什么？", "参考答案甲")

SINGLE_MD = """# 仪器上位机 C++ 与 Qt

- P001 认识 Qt 信号槽｜12:34｜https://example.com/v1
题目：第一集的题目是什么？
""" + EVAL_BLOCK + """

- P002 界面布局基础｜23:45｜https://example.com/v2

## 参考答案

- P001 的答案是参考答案甲。

| 集 | 时长 |
| --- | --- |
| P001 | 12:34 |

```python
print("hello")
```

[官方文档](https://example.com/docs)

正文里一个独特词：成品库全文检索词。
"""

ARCHIVE_MD = """# 课程册示例

- L001 课程册第一集｜10:00｜https://example.com/a1
- L002 课程册第二集｜11:00｜https://example.com/a2
- L003 课程册第三集｜12:00｜https://example.com/a3
- L004 课程册第四集｜13:00｜https://example.com/a4
- L005 课程册第五集｜14:00｜https://example.com/a5
"""


def _make_student(username, student_name, school=SCHOOL):
    user = get_user_model().objects.create_user(username, password="<redacted>")
    user.profile.school_name = school
    user.profile.student_name = student_name
    user.profile.save(update_fields=("school_name", "student_name"))
    _token, raw = DeviceToken.issue(
        user=user, device_id="dev-" + username, auth_mode=DeviceToken.AuthMode.PASSWORD,
    )
    return user, raw


def _make_teacher(username):
    user = get_user_model().objects.create_user(username, password="<redacted>")
    user.profile.role = Profile.Role.TEACHER
    user.profile.save(update_fields=("role",))
    return user


class FinishedLibraryTestBase(TemporaryReviewDatabaseMixin, TestCase):
    def setUp(self):
        super().setUp()
        self.review_settings = self.settings(REVIEW_DATABASE_PATH=self.review_database_path)
        self.review_settings.enable()
        self.addCleanup(self.review_settings.disable)
        self.teacher = _make_teacher("fl_teacher")
        self.student_a, self.raw_a = _make_student("fl_student_a", STUDENT_A)
        self.student_b, self.raw_b = _make_student("fl_student_b", STUDENT_B, school=OTHER_SCHOOL)
        self.item_single = MarkdownLibraryItem.objects.create(
            title="仪器上位机 C++ 与 Qt",
            source_filename="c-qt.md",
            source_sha256="a" * 64,
            source_markdown=SINGLE_MD,
            validation={"ok": True, "cards": 2, "videos": 2, "format": "single_card"},
            status=MarkdownLibraryItem.Status.APPROVED,
            review_note="已抽查 P001/P002 结构通过。",
            created_by=self.teacher,
        )
        self.item_archive = MarkdownLibraryItem.objects.create(
            title="课程册示例",
            source_filename="archive.md",
            source_sha256="b" * 64,
            source_markdown=ARCHIVE_MD,
            validation={"ok": True, "cards": 5, "videos": 5, "questions": 5, "format": "course_archive"},
            status=MarkdownLibraryItem.Status.APPROVED,
            review_note="课程册抽查通过。",
            created_by=self.teacher,
        )
        self.item_pending = MarkdownLibraryItem.objects.create(
            title="待复核的逐集作业",
            source_filename="pending.md",
            source_sha256="c" * 64,
            source_markdown=SINGLE_MD,
            validation={"ok": True, "cards": 2, "videos": 2, "format": "single_card"},
            status=MarkdownLibraryItem.Status.VALIDATED,
            created_by=self.teacher,
        )
        self.assignment_one = Assignment.objects.create(
            title="仪器上位机 C++ 与 Qt",
            school_name=SCHOOL,
            created_by=self.teacher,
            status=Assignment.Status.PUBLISHED,
            task_version=2,
            source_markdown=SINGLE_MD,
            source_filename="c-qt.md",
            source_sha256="a" * 64,
            deadline_at=timezone.now() + timedelta(days=14),
        )
        self.assignment_two = Assignment.objects.create(
            title="仪器上位机 C++ 与 Qt",
            school_name=OTHER_SCHOOL,
            created_by=self.teacher,
            status=Assignment.Status.PUBLISHED,
            task_version=1,
            source_markdown=SINGLE_MD,
            source_filename="c-qt.md",
            source_sha256="a" * 64,
            deadline_at=timezone.now() + timedelta(days=14),
        )
        self.library_item = LibraryItem.objects.create(
            library_item_id="LIB-20261205-FL01",
            source_md=self.item_single,
            title="仪器上位机 C++ 与 Qt",
            course_key="c-qt-fl",
            episode_count=2,
            estimated_hours=1.0,
            difficulty="B",
            audience_text="计科学生",
            default_days=14,
            status=LibraryItem.Status.LISTED,
            published_by=self.teacher,
            published_at=timezone.now(),
        )
        ClaimRecord.objects.create(
            claim_id="CLM-FL-A",
            student_id="stu-a",
            school_name=SCHOOL,
            library_item=self.library_item,
            status=ClaimRecord.Status.ACTIVE,
            start_at=timezone.now(),
            deadline_at=timezone.now() + timedelta(days=14),
        )
        ClaimRecord.objects.create(
            claim_id="CLM-FL-B",
            student_id="stu-b",
            school_name=OTHER_SCHOOL,
            library_item=self.library_item,
            status=ClaimRecord.Status.COMPLETED,
            start_at=timezone.now(),
            deadline_at=timezone.now() + timedelta(days=14),
        )
        self.list_url = reverse("teacher-finished-library")
        self.detail_url = reverse(
            "teacher-finished-library-detail", kwargs={"item_id": self.item_single.id}
        )


class FinishedLibraryListTests(FinishedLibraryTestBase):
    def test_teacher_can_open_list(self):
        self.client.force_login(self.teacher)
        response = self.client.get(self.list_url)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "成品库")
        self.assertContains(response, "仪器上位机 C++ 与 Qt")
        self.assertContains(response, "课程册示例")
        self.assertContains(response, "已发布")
        self.assertContains(response, "已批准未发布")

    def test_finished_tab_excludes_pending(self):
        self.client.force_login(self.teacher)
        response = self.client.get(self.list_url, {"tab": "finished"})
        self.assertNotContains(response, "待复核的逐集作业")
        response = self.client.get(self.list_url, {"tab": "pending"})
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "待复核的逐集作业")
        self.assertContains(response, "待复核")
        self.assertNotContains(response, "仪器上位机 C++ 与 Qt")

    def test_search_by_title_filename_and_body(self):
        self.client.force_login(self.teacher)
        response = self.client.get(self.list_url, {"q": "课程册示例"})
        self.assertContains(response, "课程册示例")
        self.assertNotContains(response, "仪器上位机 C++ 与 Qt")
        response = self.client.get(self.list_url, {"q": "archive.md"})
        self.assertContains(response, "课程册示例")
        response = self.client.get(self.list_url, {"q": "成品库全文检索词"})
        self.assertContains(response, "仪器上位机 C++ 与 Qt")
        self.assertNotContains(response, "课程册示例")
        response = self.client.get(self.list_url, {"q": "不存在的检索词"})
        self.assertNotContains(response, "仪器上位机 C++ 与 Qt")
        self.assertNotContains(response, "课程册示例")
        self.assertContains(response, "没有符合条件的成品")

    def test_format_filter(self):
        self.client.force_login(self.teacher)
        response = self.client.get(self.list_url, {"format": "single_card"})
        self.assertContains(response, "仪器上位机 C++ 与 Qt")
        self.assertNotContains(response, "课程册示例")
        response = self.client.get(self.list_url, {"format": "course_archive"})
        self.assertContains(response, "课程册示例")
        self.assertNotContains(response, "仪器上位机 C++ 与 Qt")

    def test_school_filter_by_publish_destination(self):
        self.client.force_login(self.teacher)
        response = self.client.get(self.list_url, {"school": OTHER_SCHOOL})
        self.assertContains(response, "仪器上位机 C++ 与 Qt")
        self.assertNotContains(response, "课程册示例")
        response = self.client.get(self.list_url, {"school": "不存在的学校"})
        self.assertNotContains(response, "仪器上位机 C++ 与 Qt")

    def test_publish_and_claim_counts_on_list(self):
        self.client.force_login(self.teacher)
        response = self.client.get(self.list_url)
        self.assertContains(response, "发布 2 次")
        self.assertContains(response, "认领 2 次")
        self.assertContains(response, "c-qt.md")
        self.assertContains(response, "已抽查 P001/P002 结构通过。")

    def test_pagination(self):
        self.client.force_login(self.teacher)
        response = self.client.get(self.list_url, {"page_size": 1, "page": 1})
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "第 1 / 2 页")
        response = self.client.get(self.list_url, {"page_size": 1, "page": 2})
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "第 2 / 2 页")
        response = self.client.get(self.list_url, {"page_size": 1, "page": 99})
        self.assertContains(response, "第 2 / 2 页")


class FinishedLibraryDetailTests(FinishedLibraryTestBase):
    def test_detail_renders_markdown_as_document(self):
        self.client.force_login(self.teacher)
        response = self.client.get(self.detail_url)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "<h1>仪器上位机 C++ 与 Qt</h1>")
        self.assertContains(response, "<h2>参考答案</h2>")
        self.assertContains(response, "<table>")
        self.assertContains(response, "<pre><code>")
        self.assertContains(response, 'href="https://example.com/docs"')
        self.assertContains(response, "md-card")
        self.assertContains(response, "P001")
        self.assertNotContains(response, "STUDYCHECK_EVAL_V1")

    def test_detail_shows_teacher_answers(self):
        self.client.force_login(self.teacher)
        response = self.client.get(self.detail_url)
        self.assertContains(response, "仅教师可见")
        self.assertContains(response, "参考答案甲")
        self.assertContains(response, "第一集的题目是什么？")

    def test_detail_shows_version_and_destinations(self):
        self.client.force_login(self.teacher)
        response = self.client.get(self.detail_url)
        self.assertContains(response, "v2")
        self.assertContains(response, "v1")
        self.assertContains(response, SCHOOL)
        self.assertContains(response, OTHER_SCHOOL)
        self.assertContains(response, "发布 2 次")
        self.assertContains(response, "认领 2 次")
        self.assertContains(response, "a" * 64)

    def test_detail_404_for_unknown_id(self):
        self.client.force_login(self.teacher)
        response = self.client.get(reverse("teacher-finished-library-detail", kwargs={"item_id": 999999}))
        self.assertEqual(response.status_code, 404)


class FinishedLibraryPermissionTests(FinishedLibraryTestBase):
    def test_student_gets_403(self):
        self.client.force_login(self.student_a)
        self.assertEqual(self.client.get(self.list_url).status_code, 403)
        self.assertEqual(self.client.get(self.detail_url).status_code, 403)

    def test_anonymous_redirects_to_login(self):
        response = self.client.get(self.list_url)
        self.assertEqual(response.status_code, 302)
        self.assertIn("login", response["Location"])
        response = self.client.get(self.detail_url)
        self.assertEqual(response.status_code, 302)
        self.assertIn("login", response["Location"])


class FinishedLibraryRendererTests(TestCase):
    def test_headings_tables_code_and_links(self):
        html = _render_markdown_html(
            "# 大标题\n\n## 二级\n\n| A | B |\n| --- | --- |\n| 1 | 2 |\n\n```\nx = 1\n```\n\n[链接文字](https://example.com/x) 和 **粗体** 与 `代码`。"
        )
        self.assertIn("<h1>大标题</h1>", html)
        self.assertIn("<h2>二级</h2>", html)
        self.assertIn("<table>", html)
        self.assertIn("<td>1</td>", html)
        self.assertIn("<pre><code>x = 1</code></pre>", html)
        self.assertIn('<a href="https://example.com/x"', html)
        self.assertIn("<strong>粗体</strong>", html)
        self.assertIn("<code>代码</code>", html)

    def test_html_is_escaped(self):
        html = _render_markdown_html('<script>alert("x")</script>')
        self.assertNotIn("<script>", html)
        self.assertIn("&lt;script&gt;", html)

    def test_eval_block_decodes_to_teacher_answer(self):
        html = _render_markdown_html("- P001 标题｜01:00｜https://example.com/v\n" + EVAL_BLOCK)
        self.assertIn("仅教师可见", html)
        self.assertIn("参考答案甲", html)
        self.assertNotIn("STUDYCHECK_EVAL_V1", html)

    def test_bad_eval_block_renders_nothing(self):
        # aGVsbG8 是合法字符集但解码后不是 JSON：EVAL_RE 能匹配、解码
        # 失败 → 不渲染答案段，原注释本身也不输出。
        html = _render_markdown_html("<!--STUDYCHECK_EVAL_V1:aGVsbG8-->")
        self.assertNotIn("仅教师可见", html)
        self.assertNotIn("STUDYCHECK_EVAL_V1", html)
