# -*- coding: utf-8 -*-
"""逐集笔记后端测试（0.15.0 L4 新增）。

覆盖：写 / 读 / 筛选 / 跳转锚点（集号与时间点原样落库）、删自己的笔记、
隔离（他人笔记不可见、改 id 访问不到、一律 404 不泄露存在性）、
空内容 / 超长内容 / 非法集号 / 非法时间点的校验、无令牌与非学生令牌。

学生姓名 / 学校一律用合成值（测试学生甲 / 乙、测试学校），不用真实学生信息。
笔记不碰评审库，不用 TemporaryReviewDatabaseMixin。
"""
import json

from django.contrib.auth import get_user_model
from django.test import Client, TestCase
from django.urls import reverse

from accounts.models import DeviceToken, Profile
from dashboard.models import EpisodeNote

SCHOOL = "测试学校"
STUDENT_A = "测试学生甲"
STUDENT_B = "测试学生乙"
COURSE = "cpp-qt-124"
COURSE_TITLE = "C++Qt 逐集作业"


def _auth(raw_token):
    return {"HTTP_AUTHORIZATION": "Bearer " + raw_token}


def _make_student(username, student_name, school=SCHOOL):
    user = get_user_model().objects.create_user(username, password="pw123456")
    user.profile.school_name = school
    user.profile.student_name = student_name
    user.profile.save(update_fields=("school_name", "student_name"))
    _token, raw = DeviceToken.issue(
        user=user, device_id="dev-" + username, auth_mode=DeviceToken.AuthMode.PASSWORD,
    )
    return user, raw


def _make_teacher(username):
    user = get_user_model().objects.create_user(username, password="pw123456")
    user.profile.role = Profile.Role.TEACHER
    user.profile.save(update_fields=("role",))
    _token, raw = DeviceToken.issue(
        user=user, device_id="dev-" + username, auth_mode=DeviceToken.AuthMode.PASSWORD,
    )
    return user, raw


def _note_payload(**overrides):
    payload = {
        "student_id": STUDENT_A,
        "school_name": SCHOOL,
        "course_key": COURSE,
        "course_title": COURSE_TITLE,
        "episode_number": 37,
        "position_seconds": 125,
        "content": "第 37 集这里没看懂：信号和槽到底谁先触发。",
    }
    payload.update(overrides)
    return payload


class NotesTestBase(TestCase):
    def setUp(self):
        self.teacher, self.raw_teacher = _make_teacher("notes_teacher")
        self.student_a, self.raw_a = _make_student("notes_student_a", STUDENT_A)
        self.student_b, self.raw_b = _make_student("notes_student_b", STUDENT_B)
        self.list_url = reverse("api-notes")
        self.note_a1 = EpisodeNote.objects.create(
            student_id=STUDENT_A, school_name=SCHOOL, course_key=COURSE,
            course_title=COURSE_TITLE, episode_number=37, position_seconds=125,
            content="甲的第 37 集笔记。",
        )
        self.note_a2 = EpisodeNote.objects.create(
            student_id=STUDENT_A, school_name=SCHOOL, course_key="optics-b-92",
            course_title="光学路线 B", episode_number=5, position_seconds=30,
            content="甲的光学第 5 集笔记。",
        )
        self.note_b1 = EpisodeNote.objects.create(
            student_id=STUDENT_B, school_name=SCHOOL, course_key=COURSE,
            course_title=COURSE_TITLE, episode_number=37, position_seconds=200,
            content="乙的第 37 集笔记。",
        )

    def _post_note(self, raw=None, **payload):
        return self.client.post(
            self.list_url,
            data=json.dumps(_note_payload(**payload)),
            content_type="application/json",
            **_auth(raw or self.raw_a),
        )

    def _get_list(self, raw=None, **params):
        return self.client.get(self.list_url, data=params, **_auth(raw or self.raw_a))

    def _detail_url(self, note_id):
        return reverse("api-note-detail", kwargs={"note_id": note_id})


class NoteCreateTests(NotesTestBase):
    def test_create_ok_anchor_fields_exact(self):
        """写一条笔记：201，课程包 / 集号 / 时间点原样落库，MM:SS 展示正确。"""
        response = self._post_note()
        self.assertEqual(response.status_code, 201)
        data = response.json()
        self.assertEqual(data["course_key"], COURSE)
        self.assertEqual(data["episode_number"], 37)
        self.assertEqual(data["position_seconds"], 125)
        self.assertEqual(data["position_label"], "02:05")
        self.assertEqual(data["student_id"], STUDENT_A)
        note = EpisodeNote.objects.get(id=data["note_id"])
        self.assertEqual(note.content, "第 37 集这里没看懂：信号和槽到底谁先触发。")

    def test_create_position_zero_default(self):
        response = self._post_note(position_seconds=0)
        self.assertEqual(response.status_code, 201)
        self.assertEqual(response.json()["position_label"], "00:00")

    def test_create_long_position_label(self):
        response = self._post_note(position_seconds=4500)
        self.assertEqual(response.status_code, 201)
        self.assertEqual(response.json()["position_label"], "75:00")

    def test_create_empty_content_400(self):
        self.assertEqual(self._post_note(content="   ").status_code, 400)

    def test_create_missing_content_400(self):
        payload = _note_payload()
        del payload["content"]
        response = self.client.post(
            self.list_url, data=json.dumps(payload),
            content_type="application/json", **_auth(self.raw_a),
        )
        self.assertEqual(response.status_code, 400)

    def test_create_too_long_content_400(self):
        self.assertEqual(self._post_note(content="x" * 2001).status_code, 400)
        self.assertEqual(self._post_note(content="x" * 2000).status_code, 201)

    def test_create_bad_episode_400(self):
        for bad in (0, -1, "第37集", None):
            with self.subTest(bad=bad):
                self.assertEqual(self._post_note(episode_number=bad).status_code, 400)

    def test_create_bad_position_400(self):
        for bad in (-5, 86401, "三分钟"):
            with self.subTest(bad=bad):
                self.assertEqual(self._post_note(position_seconds=bad).status_code, 400)

    def test_create_missing_course_key_400(self):
        self.assertEqual(self._post_note(course_key="").status_code, 400)

    def test_create_no_token_401(self):
        response = self.client.post(
            self.list_url, data=json.dumps(_note_payload()),
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 401)

    def test_create_teacher_token_403(self):
        self.assertEqual(self._post_note(raw=self.raw_teacher).status_code, 403)

    def test_create_mismatched_identity_403(self):
        """令牌是甲的，body 里写乙：403，不能替别人记笔记。"""
        response = self._post_note(student_id=STUDENT_B)
        self.assertEqual(response.status_code, 403)
        self.assertFalse(EpisodeNote.objects.filter(
            student_id=STUDENT_B, content__contains="信号和槽").exists())


class NoteListTests(NotesTestBase):
    def test_list_only_own_notes(self):
        """读接口只返回自己的笔记：甲看到 2 条，乙的 1 条不可见。"""
        response = self._get_list()
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertEqual(data["total"], 2)
        self.assertEqual({n["note_id"] for n in data["notes"]}, {self.note_a1.id, self.note_a2.id})
        self.assertNotIn(self.note_b1.id, {n["note_id"] for n in data["notes"]})

    def test_list_filter_by_course(self):
        response = self._get_list(course_key=COURSE)
        data = response.json()
        self.assertEqual(data["total"], 1)
        self.assertEqual(data["notes"][0]["note_id"], self.note_a1.id)

    def test_list_filter_by_episode(self):
        response = self._get_list(course_key=COURSE, episode_number=37)
        self.assertEqual(response.json()["total"], 1)
        response = self._get_list(episode_number=5)
        self.assertEqual(response.json()["total"], 1)
        self.assertEqual(response.json()["notes"][0]["note_id"], self.note_a2.id)

    def test_list_courses_summary_only_own(self):
        """汇总页的课程下拉只含自己的课程，不泄露别人的课。"""
        data = self._get_list().json()
        keys = {c["course_key"] for c in data["courses"]}
        self.assertEqual(keys, {COURSE, "optics-b-92"})
        counts = {c["course_key"]: c["count"] for c in data["courses"]}
        self.assertEqual(counts[COURSE], 1)

    def test_list_no_token_401(self):
        self.assertEqual(self.client.get(self.list_url).status_code, 401)

    def test_list_other_student_sees_only_theirs(self):
        data = self._get_list(raw=self.raw_b).json()
        self.assertEqual(data["total"], 1)
        self.assertEqual(data["notes"][0]["note_id"], self.note_b1.id)


class NoteDetailTests(NotesTestBase):
    def test_get_own_200(self):
        response = self.client.get(self._detail_url(self.note_a1.id), **_auth(self.raw_a))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["position_label"], "02:05")

    def test_get_other_note_404(self):
        """改 id 访问别人的笔记：404，不泄露存在性。"""
        response = self.client.get(self._detail_url(self.note_b1.id), **_auth(self.raw_a))
        self.assertEqual(response.status_code, 404)

    def test_get_missing_404(self):
        response = self.client.get(self._detail_url(999999), **_auth(self.raw_a))
        self.assertEqual(response.status_code, 404)

    def test_delete_own_then_gone(self):
        response = self.client.delete(self._detail_url(self.note_a1.id), **_auth(self.raw_a))
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.json()["deleted"])
        self.assertFalse(EpisodeNote.objects.filter(id=self.note_a1.id).exists())
        self.assertEqual(self.client.get(self._detail_url(self.note_a1.id), **_auth(self.raw_a)).status_code, 404)

    def test_delete_other_note_404_and_still_exists(self):
        """删别人的笔记：404，且那条笔记还在。"""
        response = self.client.delete(self._detail_url(self.note_b1.id), **_auth(self.raw_a))
        self.assertEqual(response.status_code, 404)
        self.assertTrue(EpisodeNote.objects.filter(id=self.note_b1.id).exists())

    def test_delete_missing_404(self):
        response = self.client.delete(self._detail_url(999999), **_auth(self.raw_a))
        self.assertEqual(response.status_code, 404)

    def test_delete_no_token_401(self):
        self.assertEqual(self.client.delete(self._detail_url(self.note_a1.id)).status_code, 401)

    def test_delete_does_not_touch_others(self):
        """删自己一条，自己的另一条与别人的都还在。"""
        self.client.delete(self._detail_url(self.note_a1.id), **_auth(self.raw_a))
        self.assertTrue(EpisodeNote.objects.filter(id=self.note_a2.id).exists())
        self.assertTrue(EpisodeNote.objects.filter(id=self.note_b1.id).exists())
