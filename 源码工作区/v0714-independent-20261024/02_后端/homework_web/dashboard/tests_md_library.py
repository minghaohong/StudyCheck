import base64
import hashlib
import json
from io import StringIO
from pathlib import Path

from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import CommandError, call_command
from django.test import TestCase
from django.urls import reverse

from accounts.models import Profile
from .md_library import record_remote_verification, remote_verification_ok, validate_markdown
from .models import Assignment, AssignmentVersion, MarkdownLibraryItem

# SC-41-5：远端核对的 CI fixture（仓库内固定文件，不联网）。
REPO_ROOT = Path(__file__).resolve().parents[5]  # …/dashboard→…/homework_web→…/02_后端→…/v0714→…/源码工作区→仓库根
REMOTE_FIXTURE = REPO_ROOT / "docs" / "evidence" / "SC-41" / "remote-fixture.json"

# 两集控样：与 fixture 真值一致（P001 04:49=289s，P002 08:39=519s，BV1tDsgzxECr）。
REMOTE_VALID_MD = """# 控样｜逐集作业

## 逐集学习任务

- P001 Python 入门第 1 讲｜04:49｜https://www.bilibili.com/video/BV1tDsgzxECr/?p=1
  - 题目：第 1 讲：结合本集内容，说明一个核心概念并给出可验证的操作步骤。
- P002 Python 入门第 2 讲｜08:39｜https://www.bilibili.com/video/BV1tDsgzxECr/?p=2
  - 题目：第 2 讲：结合本集内容，说明一个核心概念并给出可验证的操作步骤。
"""


def _mark_remote_passed(item):
    """测试里直接记一条已通过的远端核对（绑定当前内容摘要）。"""
    return record_remote_verification(
        item, status="passed", errors=[], checked_at="2026-12-01T00:00:00+00:00",
        source="fixture", mismatches=0,
    )


def sample_md():
    payload = {
        "schema": "STUDYCHECK_EVAL_V1", "task_id": "T001",
        "video_duration_seconds": 41, "watch_required_seconds": 41,
        "answer_window_minutes": 20, "total": 10,
        "questions": [{"id": "Q1", "question": "写出视频中的一步操作", "reference_answer": "能复述一步真实操作",
                       "points": 10, "rubric": [{"point": "准确", "score": 10}]}],
    }
    encoded = base64.urlsafe_b64encode(json.dumps(payload, ensure_ascii=False).encode()).decode().rstrip("=")
    return ("# 示例课\n\n### Day01｜第1天\n"
            "- P001 示例视频｜00:00:41｜https://www.bilibili.com/video/BV1sqNb6TEss/\n"
            "  - 题目：写出视频中的一步操作\n"
            f"<!--STUDYCHECK_EVAL_V1:{encoded}-->\n")


def sample_archive_md(cards: int = 6) -> str:
    """A minimal course-book markdown: single H1 plus L###/title card blocks."""
    lines = ["# 课程册示例｜逐集学习作业", ""]
    for i in range(1, cards + 1):
        lines += [
            f"L{i:03d} / 第{i}课 示例标题",
            f"01 主题{i}｜第1周｜L{i:03d}｜00:01:{i:02d}｜主讲",
            f"https://www.bilibili.com/video/BV1sqNb6TEss/?p={i}",
            "1. 写出本集的关键操作",
            f"作业1｜完成第{i}课的练习并记录证据",
            "",
        ]
    return "\n".join(lines)


class MarkdownLibraryTests(TestCase):
    def setUp(self):
        users = get_user_model().objects
        self.teacher = users.create_user("md_library_teacher", password="ExamplePass2026!")
        self.teacher.profile.role = Profile.Role.TEACHER
        self.teacher.profile.save(update_fields=["role"])
        self.student = users.create_user("md_library_student", password="ExamplePass2026!")
        self.student.profile.role = Profile.Role.STUDENT
        self.student.profile.student_name = "学生甲"
        self.student.profile.school_name = "示例学校"
        self.student.profile.save(update_fields=["role", "student_name", "school_name"])
        self.other = users.create_user("md_library_other", password="ExamplePass2026!")
        self.other.profile.role = Profile.Role.STUDENT
        self.other.profile.student_name = "学生乙"
        self.other.profile.school_name = "示例学校"
        self.other.profile.save(update_fields=["role", "student_name", "school_name"])
        self.client.force_login(self.teacher)

    def test_rejects_mismatched_duration_and_rubric(self):
        original = sample_md()
        self.assertTrue(validate_markdown(original)["ok"])
        self.assertFalse(validate_markdown(original.replace("00:00:41", "00:20:00"))["ok"])
        self.assertFalse(validate_markdown(original.replace("STUDYCHECK_EVAL_V1", "BROKEN"))["ok"])

    def test_upload_approve_publish_scopes_one_student_and_keeps_source(self):
        original = sample_md()
        upload = SimpleUploadedFile("sample.md", b"\xef\xbb\xbf" + original.encode("utf-8"), content_type="text/markdown")
        response = self.client.post(reverse("teacher-md-library"), {"title": "示例课", "markdown": upload})
        self.assertEqual(response.status_code, 302)
        item = MarkdownLibraryItem.objects.get()
        self.assertEqual(item.status, MarkdownLibraryItem.Status.VALIDATED)
        self.assertEqual(item.source_sha256, hashlib.sha256(original.encode()).hexdigest())
        _mark_remote_passed(item)  # SC-41-5：approve 前须远端核对通过
        self.client.post(reverse("teacher-md-library-approve", args=[item.id]), {"review_note": "已核对视频与题目依据"})
        self.assertEqual(self.client.post(reverse("teacher-md-library-publish", args=[item.id]), {
            "school_name": "示例学校", "student_ids": [str(self.student.profile.id)],
        }).status_code, 302)
        assignment = Assignment.objects.get()
        self.assertEqual(assignment.source_markdown, original)
        self.assertEqual(AssignmentVersion.objects.filter(assignment=assignment).count(), 1)
        mine = self.client.get(reverse("api-assignment-list"), {"student_id": "学生甲", "school_name": "示例学校"}).json()
        other = self.client.get(reverse("api-assignment-list"), {"student_id": "学生乙", "school_name": "示例学校"}).json()
        self.assertEqual(len(mine["assignments"]), 1)
        self.assertEqual(other["assignments"], [])

    def test_archive_shape_detected_and_stored(self):
        text = sample_archive_md()
        result = validate_markdown(text)
        self.assertTrue(result["ok"], result.get("problems"))
        self.assertEqual(result["format"], "course_archive")
        self.assertGreaterEqual(result["cards"], 5)
        upload = SimpleUploadedFile("book.md", text.encode("utf-8"), content_type="text/markdown")
        self.assertEqual(self.client.post(reverse("teacher-md-library"), {"markdown": upload}).status_code, 302)
        item = MarkdownLibraryItem.objects.get()
        self.assertEqual(item.validation["format"], "course_archive")
        self.assertEqual(item.validation["cards"], result["cards"])

    def test_approve_requires_review_note(self):
        text = sample_archive_md()
        upload = SimpleUploadedFile("book.md", text.encode("utf-8"), content_type="text/markdown")
        self.client.post(reverse("teacher-md-library"), {"markdown": upload})
        item = MarkdownLibraryItem.objects.get()
        # 空备注不能通过内容复核
        self.client.post(reverse("teacher-md-library-approve", args=[item.id]), {"review_note": ""})
        item.refresh_from_db()
        self.assertEqual(item.status, MarkdownLibraryItem.Status.VALIDATED)
        # 有依据的备注才能标记可下发（且须远端核对通过）
        _mark_remote_passed(item)
        self.client.post(reverse("teacher-md-library-approve", args=[item.id]), {"review_note": "已抽查第1-6卡视频与题目"})
        item.refresh_from_db()
        self.assertEqual(item.status, MarkdownLibraryItem.Status.APPROVED)

    def test_archive_materializes_to_student_with_matching_sha(self):
        """Teacher MD -> Assignment -> student API must deliver a byte-exact MD whose
        SHA matches what the desktop client recomputes before saving."""
        text = sample_archive_md()
        upload = SimpleUploadedFile("book.md", text.encode("utf-8"), content_type="text/markdown")
        self.client.post(reverse("teacher-md-library"), {"markdown": upload})
        item = MarkdownLibraryItem.objects.get()
        _mark_remote_passed(item)  # SC-41-5：approve 前须远端核对通过
        self.client.post(reverse("teacher-md-library-approve", args=[item.id]), {"review_note": "已抽查视频与题目依据"})
        self.client.post(reverse("teacher-md-library-publish", args=[item.id]), {
            "school_name": "示例学校", "student_ids": [str(self.student.profile.id)],
        })
        payload = self.client.get(reverse("api-assignment-list"), {"student_id": "学生甲", "school_name": "示例学校"}).json()
        self.assertEqual(len(payload["assignments"]), 1)
        delivered = payload["assignments"][0]
        md = delivered.get("source_markdown") or ""
        self.assertTrue(md.strip())
        # 前端 save_assignment_markdown 会做 sha256(source_markdown.encode('utf-8'))
        self.assertEqual(hashlib.sha256(md.encode("utf-8")).hexdigest(), delivered.get("source_sha256"))
        self.assertTrue(delivered.get("source_filename", "").endswith(".md"))
        self.assertEqual(delivered.get("task_version"), 1)


class MarkdownShapeDetectionTests(TestCase):
    """两种形态的识别与校验必须自洽：识别成课程册就别再说卡不够。"""

    def test_archive_index_rows_are_not_counted_as_cards(self):
        """PDF 索引行 ``L01 / 00 L001`` 不能算成一张卡（否则卡数虚高）。"""
        body = sample_archive_md(cards=5).splitlines()
        index_rows = [f"L{i:02d} / 00 L{i:03d}" for i in range(1, 4)]
        text = "\n".join(body[:2] + index_rows + body[2:])
        result = validate_markdown(text)
        self.assertEqual(result["format"], "course_archive")
        self.assertEqual(result["cards"], 5)

    def test_neither_shape_fails_closed_with_readable_reason(self):
        """既不是逐集也不是课程册时，必须给出可读原因，不能抛异常。"""
        result = validate_markdown("# 说明文档\n\n这里只有一段说明，没有卡片。\n")
        self.assertFalse(result["ok"])
        self.assertEqual(result["format"], "single_card")
        self.assertTrue(result["problems"])

    def test_archive_missing_urls_is_rejected(self):
        """课程册每张卡都要有受支持平台的视频链接，缺链接即拒。"""
        text = sample_archive_md(cards=6).replace("https://www.bilibili.com/video/BV1sqNb6TEss/?p=1", "")
        result = validate_markdown(text)
        self.assertFalse(result["ok"])
        self.assertTrue(any("视频链接" in p for p in result["problems"]))


class RemoteVerificationGateTests(TestCase):
    """SC-41-5：approve 必须过远端核验门；核对由管理命令跑、结果记进 validation。"""

    def setUp(self):
        users = get_user_model().objects
        self.teacher = users.create_user("md_remote_teacher", password="ExamplePass2026!")
        self.teacher.profile.role = Profile.Role.TEACHER
        self.teacher.profile.save(update_fields=["role"])
        self.client.force_login(self.teacher)

    def _create_item(self, text=REMOTE_VALID_MD):
        digest = hashlib.sha256(text.encode("utf-8")).hexdigest()
        return MarkdownLibraryItem.objects.create(
            title="控样课", source_filename="sample.md", source_sha256=digest,
            source_markdown=text, validation={"ok": True, "cards": 2, "format": "single_card"},
            created_by=self.teacher,
        )

    def _approve(self, item, note="已抽查视频与题目依据"):
        return self.client.post(
            reverse("teacher-md-library-approve", args=[item.id]), {"review_note": note}
        )

    def test_approve_blocked_without_remote_verification(self):
        item = self._create_item()
        self._approve(item)
        item.refresh_from_db()
        self.assertEqual(item.status, MarkdownLibraryItem.Status.VALIDATED)
        self.assertFalse(remote_verification_ok(item)[0])

    def test_approve_blocked_when_remote_failed(self):
        item = self._create_item()
        record_remote_verification(item, status="failed", errors=["P001 远端时长偏差超过 ±2s"],
                                   checked_at="2026-12-01T00:00:00+00:00", source="fixture", mismatches=1)
        self._approve(item)
        item.refresh_from_db()
        self.assertEqual(item.status, MarkdownLibraryItem.Status.VALIDATED)

    def test_approve_blocked_when_content_changed_after_check(self):
        item = self._create_item()
        _mark_remote_passed(item)
        # 内容变了、摘要变了：旧核对记录不再绑定当前内容，必须重核。
        item.source_sha256 = "0" * 64
        item.save(update_fields=["source_sha256"])
        self.assertFalse(remote_verification_ok(item)[0])
        self._approve(item)
        item.refresh_from_db()
        self.assertEqual(item.status, MarkdownLibraryItem.Status.VALIDATED)

    def test_approve_passes_after_remote_verification(self):
        item = self._create_item()
        _mark_remote_passed(item)
        self.assertTrue(remote_verification_ok(item)[0])
        self._approve(item)
        item.refresh_from_db()
        self.assertEqual(item.status, MarkdownLibraryItem.Status.APPROVED)

    def test_remote_verify_command_passes_with_fixture(self):
        self.assertTrue(REMOTE_FIXTURE.is_file(), f"fixture 不存在：{REMOTE_FIXTURE}")
        item = self._create_item()
        out = StringIO()
        call_command("md_library_remote_verify", item.pk, fixture=REMOTE_FIXTURE, stdout=out, stderr=StringIO())
        summary = json.loads(out.getvalue())
        self.assertEqual(summary["status"], "passed")
        self.assertEqual(summary["remote_checks"], "2/2")
        item.refresh_from_db()
        record = item.validation["remote_verification"]
        self.assertEqual(record["status"], "passed")
        self.assertEqual(record["source_sha256"], item.source_sha256)
        # 核对通过后 approve 放行
        self._approve(item)
        item.refresh_from_db()
        self.assertEqual(item.status, MarkdownLibraryItem.Status.APPROVED)

    def test_remote_verify_command_records_failed_on_mismatch(self):
        bad = REMOTE_VALID_MD.replace("04:49", "04:46")  # 本地 286s vs 远端 289s，超 ±2s
        item = self._create_item(text=bad)
        out = StringIO()
        with self.assertRaises(CommandError):
            call_command("md_library_remote_verify", item.pk, fixture=REMOTE_FIXTURE, stdout=out, stderr=StringIO())
        summary = json.loads(out.getvalue())
        self.assertEqual(summary["status"], "failed")
        self.assertIn("±2s", summary["remote_errors"][0])
        item.refresh_from_db()
        self.assertEqual(item.validation["remote_verification"]["status"], "failed")
        self._approve(item)
        item.refresh_from_db()
        self.assertEqual(item.status, MarkdownLibraryItem.Status.VALIDATED)

    def test_remote_verify_command_dry_run_writes_nothing(self):
        item = self._create_item()
        out = StringIO()
        call_command("md_library_remote_verify", item.pk, fixture=REMOTE_FIXTURE,
                     dry_run=True, stdout=out, stderr=StringIO())
        item.refresh_from_db()
        self.assertNotIn("remote_verification", item.validation)


class DifficultyTierTests(TestCase):
    """SC-43：难度分档进校验与入库；老 MD 的校验行为不变。"""

    def setUp(self):
        users = get_user_model().objects
        self.teacher = users.create_user("md_tier_teacher", password="ExamplePass2026!")
        self.teacher.profile.role = Profile.Role.TEACHER
        self.teacher.profile.save(update_fields=["role"])
        self.client.force_login(self.teacher)

    def test_validate_reports_tier_counts(self):
        text = sample_md().replace(
            "  - 题目：写出视频中的一步操作\n",
            "  - 题目：写出视频中的一步操作\n  - 难度：B\n",
        )
        result = validate_markdown(text)
        self.assertTrue(result["ok"], result.get("problems"))
        self.assertEqual(result["difficulties"], {"A": 0, "B": 1, "C": 0, "ungraded": 0})

    def test_validate_old_md_reports_all_ungraded(self):
        result = validate_markdown(sample_md())
        self.assertTrue(result["ok"])
        self.assertEqual(result["difficulties"], {"A": 0, "B": 0, "C": 0, "ungraded": 1})
        # 老 MD 的行为口径不变：ok/problems/cards/videos/format 与改动前一致。
        self.assertEqual(result["problems"], [])
        self.assertEqual(result["cards"], 1)
        self.assertEqual(result["videos"], 1)
        self.assertEqual(result["format"], "single_card")

    def test_validate_archive_tier_counts(self):
        text = sample_archive_md(cards=6)
        text = text.replace("L001 / 第1课 示例标题\n", "L001 / 第1课 示例标题\n- 难度：A\n", 1)
        text = text.replace("L002 / 第2课 示例标题\n", "L002 / 第2课 示例标题\n- 难度：b\n", 1)
        result = validate_markdown(text)
        self.assertTrue(result["ok"], result.get("problems"))
        self.assertEqual(result["format"], "course_archive")
        self.assertEqual(result["difficulties"], {"A": 1, "B": 1, "C": 0, "ungraded": 4})

    def test_validate_ignores_invalid_tier(self):
        text = sample_md().replace(
            "  - 题目：写出视频中的一步操作\n",
            "  - 题目：写出视频中的一步操作\n  - 难度：D\n",
        )
        result = validate_markdown(text)
        self.assertTrue(result["ok"], result.get("problems"))
        self.assertEqual(result["difficulties"], {"A": 0, "B": 0, "C": 0, "ungraded": 1})

    def test_upload_stores_difficulties_and_sha_changes_with_tier(self):
        """只改档位行：全文 sha256 必变（档位算进哈希），两份各存各的汇总。"""
        tier_b = sample_md().replace(
            "  - 题目：写出视频中的一步操作\n",
            "  - 题目：写出视频中的一步操作\n  - 难度：B\n",
        )
        tier_c = tier_b.replace("  - 难度：B\n", "  - 难度：C\n")
        self.assertNotEqual(hashlib.sha256(tier_b.encode()).hexdigest(),
                            hashlib.sha256(tier_c.encode()).hexdigest())
        self.client.post(reverse("teacher-md-library"),
                         {"markdown": SimpleUploadedFile("b.md", tier_b.encode("utf-8"))})
        self.client.post(reverse("teacher-md-library"),
                         {"markdown": SimpleUploadedFile("c.md", tier_c.encode("utf-8"))})
        self.assertEqual(MarkdownLibraryItem.objects.count(), 2)
        by_sha = {item.source_sha256: item for item in MarkdownLibraryItem.objects.all()}
        item_b = by_sha[hashlib.sha256(tier_b.encode()).hexdigest()]
        item_c = by_sha[hashlib.sha256(tier_c.encode()).hexdigest()]
        self.assertEqual(item_b.validation["difficulties"], {"A": 0, "B": 1, "C": 0, "ungraded": 0})
        self.assertEqual(item_c.validation["difficulties"], {"A": 0, "B": 0, "C": 1, "ungraded": 0})
