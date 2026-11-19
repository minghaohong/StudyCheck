import base64
import hashlib
import json

from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase
from django.urls import reverse

from accounts.models import Profile
from .md_library import validate_markdown
from .models import Assignment, AssignmentVersion, MarkdownLibraryItem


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
        self.client.post(reverse("teacher-md-library-approve", args=[item.id]), {"review_note": "已核对"})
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
