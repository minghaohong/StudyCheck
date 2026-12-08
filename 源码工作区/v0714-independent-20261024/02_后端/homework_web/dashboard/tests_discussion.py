# -*- coding: utf-8 -*-
"""逐集问答讨论后端测试（0.15.0 L7 新增）。

覆盖：提问 / 回复（学生与教师）/ 点赞切换 / 教师置顶 / 按集列出
（含置顶优先、回复嵌套、liked_by_me）/ 教师端未答问题列表（时间正序、
回复后移出、课程与集号筛选）/ 单条读，以及空内容 / 超长内容 / 非法集号 /
非法 pinned / 回复的回复 / 置顶回复等校验、无令牌与角色越权。

学生姓名 / 学校一律用合成值（测试学生甲 / 乙、测试学校），不用真实学生信息。
问答不碰评审库，不用 TemporaryReviewDatabaseMixin。
"""
import json

from django.contrib.auth import get_user_model
from django.test import Client, TestCase
from django.urls import reverse

from accounts.models import DeviceToken, Profile
from dashboard.models import EpisodeDiscussion, EpisodeDiscussionLike

SCHOOL = "测试学校"
STUDENT_A = "测试学生甲"
STUDENT_B = "测试学生乙"
TEACHER_USERNAME = "discuss_teacher"
COURSE = "cpp-qt-124"
COURSE_TITLE = "C++Qt 逐集作业"
COURSE2 = "optics-b-92"
COURSE2_TITLE = "光学路线 B"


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


def _question_payload(**overrides):
    payload = {
        "student_id": STUDENT_A,
        "school_name": SCHOOL,
        "course_key": COURSE,
        "course_title": COURSE_TITLE,
        "episode_number": 37,
        "content": "第 37 集这里没看懂：信号和槽到底谁先触发。",
    }
    payload.update(overrides)
    return payload


class DiscussionTestBase(TestCase):
    def setUp(self):
        self.teacher, self.raw_teacher = _make_teacher(TEACHER_USERNAME)
        self.student_a, self.raw_a = _make_student("discuss_student_a", STUDENT_A)
        self.student_b, self.raw_b = _make_student("discuss_student_b", STUDENT_B)
        self.list_url = reverse("api-discussions")
        self.unanswered_url = reverse("api-teacher-discussions-unanswered")
        self.q_a1 = EpisodeDiscussion.objects.create(
            course_key=COURSE, course_title=COURSE_TITLE, episode_number=37,
            parent=None, author_kind=EpisodeDiscussion.AuthorKind.STUDENT,
            author_name=STUDENT_A, school_name=SCHOOL,
            content="甲的第 37 集问题：信号和槽到底谁先触发。",
        )
        self.r_a1 = EpisodeDiscussion.objects.create(
            course_key=COURSE, course_title=COURSE_TITLE, episode_number=37,
            parent=self.q_a1, author_kind=EpisodeDiscussion.AuthorKind.TEACHER,
            author_name=TEACHER_USERNAME, school_name="",
            content="教师回甲：信号先发，槽随后执行。",
        )
        self.q_a2 = EpisodeDiscussion.objects.create(
            course_key=COURSE2, course_title=COURSE2_TITLE, episode_number=5,
            parent=None, author_kind=EpisodeDiscussion.AuthorKind.STUDENT,
            author_name=STUDENT_A, school_name=SCHOOL,
            content="甲的光学第 5 集问题。",
        )
        self.q_b1 = EpisodeDiscussion.objects.create(
            course_key=COURSE, course_title=COURSE_TITLE, episode_number=37,
            parent=None, author_kind=EpisodeDiscussion.AuthorKind.STUDENT,
            author_name=STUDENT_B, school_name=SCHOOL,
            content="乙的第 37 集问题。",
        )
        EpisodeDiscussionLike.objects.create(
            discussion=self.q_a2, student_id=STUDENT_B, school_name=SCHOOL,
        )
        self.q_a2.like_count = 1
        self.q_a2.save(update_fields=("like_count",))

    def _post_question(self, raw=None, **payload):
        return self.client.post(
            self.list_url,
            data=json.dumps(_question_payload(**payload)),
            content_type="application/json",
            **_auth(raw or self.raw_a),
        )

    def _get_list(self, raw=None, **params):
        return self.client.get(self.list_url, data=params, **_auth(raw or self.raw_a))

    def _get_unanswered(self, raw=None, **params):
        return self.client.get(self.unanswered_url, data=params, **_auth(raw or self.raw_teacher))

    def _detail_url(self, discussion_id):
        return reverse("api-discussion-detail", kwargs={"discussion_id": discussion_id})

    def _replies_url(self, discussion_id):
        return reverse("api-discussion-replies", kwargs={"discussion_id": discussion_id})

    def _like_url(self, discussion_id):
        return reverse("api-discussion-like", kwargs={"discussion_id": discussion_id})

    def _pin_url(self, discussion_id):
        return reverse("api-discussion-pin", kwargs={"discussion_id": discussion_id})

    def _post_reply(self, discussion_id, raw, content):
        return self.client.post(
            self._replies_url(discussion_id),
            data=json.dumps({"content": content}),
            content_type="application/json",
            **_auth(raw),
        )

    def _post_like(self, discussion_id, raw=None):
        return self.client.post(
            self._like_url(discussion_id),
            data=json.dumps({}),
            content_type="application/json",
            **_auth(raw or self.raw_a),
        )

    def _post_pin(self, discussion_id, raw=None, **payload):
        return self.client.post(
            self._pin_url(discussion_id),
            data=json.dumps(payload),
            content_type="application/json",
            **_auth(raw or self.raw_teacher),
        )


class DiscussionAskTests(DiscussionTestBase):
    def test_ask_ok_anchor_fields_exact(self):
        """提问：201，课程包 / 集号 / 作者原样落库，默认未置顶、0 回复、0 赞。"""
        response = self._post_question()
        self.assertEqual(response.status_code, 201)
        data = response.json()
        self.assertEqual(data["course_key"], COURSE)
        self.assertEqual(data["episode_number"], 37)
        self.assertEqual(data["author_kind"], "student")
        self.assertEqual(data["author_name"], STUDENT_A)
        self.assertIsNone(data["parent_id"])
        self.assertFalse(data["is_pinned"])
        self.assertEqual(data["reply_count"], 0)
        self.assertEqual(data["like_count"], 0)
        self.assertFalse(data["liked_by_me"])
        post = EpisodeDiscussion.objects.get(id=data["discussion_id"])
        self.assertEqual(post.content, "第 37 集这里没看懂：信号和槽到底谁先触发。")

    def test_ask_empty_content_400(self):
        self.assertEqual(self._post_question(content="   ").status_code, 400)

    def test_ask_too_long_content_400(self):
        self.assertEqual(self._post_question(content="x" * 2001).status_code, 400)
        self.assertEqual(self._post_question(content="x" * 2000).status_code, 201)

    def test_ask_bad_episode_400(self):
        for bad in (0, -1, "第37集", None):
            with self.subTest(bad=bad):
                self.assertEqual(self._post_question(episode_number=bad).status_code, 400)

    def test_ask_missing_course_key_400(self):
        self.assertEqual(self._post_question(course_key="").status_code, 400)

    def test_ask_no_token_401(self):
        response = self.client.post(
            self.list_url, data=json.dumps(_question_payload()),
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 401)

    def test_ask_teacher_token_403(self):
        """教师不能发问题：教师的入口是回复，不是提问。"""
        self.assertEqual(self._post_question(raw=self.raw_teacher).status_code, 403)

    def test_ask_mismatched_identity_403(self):
        """令牌是甲的，body 里写乙：403，不能替别人提问。"""
        response = self._post_question(student_id=STUDENT_B)
        self.assertEqual(response.status_code, 403)
        self.assertFalse(EpisodeDiscussion.objects.filter(
            author_name=STUDENT_B, content__contains="信号和槽").exists())


class DiscussionReplyTests(DiscussionTestBase):
    def test_reply_student_ok_inherits_anchor(self):
        """学生回复：201，课程包 / 集号从父问题继承，作者是学生本人。"""
        response = self._post_reply(self.q_b1.id, self.raw_a, "同学回乙：我也卡在这里。")
        self.assertEqual(response.status_code, 201)
        data = response.json()
        self.assertEqual(data["parent_id"], self.q_b1.id)
        self.assertEqual(data["course_key"], COURSE)
        self.assertEqual(data["episode_number"], 37)
        self.assertEqual(data["author_kind"], "student")
        self.assertEqual(data["author_name"], STUDENT_A)

    def test_reply_teacher_ok(self):
        """教师回复：201，作者身份是教师，显示名是教师账号名。"""
        response = self._post_reply(self.q_b1.id, self.raw_teacher, "教师回乙：看第 36 集 12 分钟处。")
        self.assertEqual(response.status_code, 201)
        data = response.json()
        self.assertEqual(data["parent_id"], self.q_b1.id)
        self.assertEqual(data["author_kind"], "teacher")
        self.assertEqual(data["author_name"], TEACHER_USERNAME)

    def test_reply_missing_question_404(self):
        response = self._post_reply(999999, self.raw_a, "回一个不存在的问题。")
        self.assertEqual(response.status_code, 404)

    def test_reply_to_reply_400(self):
        """回复的回复：400，只允许一层结构。"""
        response = self._post_reply(self.r_a1.id, self.raw_a, "追问教师的回复。")
        self.assertEqual(response.status_code, 400)

    def test_reply_empty_content_400(self):
        response = self._post_reply(self.q_b1.id, self.raw_a, "   ")
        self.assertEqual(response.status_code, 400)

    def test_reply_no_token_401(self):
        response = self.client.post(
            self._replies_url(self.q_b1.id),
            data=json.dumps({"content": "没令牌的回复。"}),
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 401)

    def test_reply_increments_reply_count(self):
        self._post_reply(self.q_b1.id, self.raw_a, "同学回乙：我也卡在这里。")
        data = self._get_list(course_key=COURSE, episode_number=37).json()
        target = next(q for q in data["questions"] if q["discussion_id"] == self.q_b1.id)
        self.assertEqual(target["reply_count"], 1)
        self.assertEqual(len(target["replies"]), 1)
        self.assertEqual(target["replies"][0]["content"], "同学回乙：我也卡在这里。")


class DiscussionLikeTests(DiscussionTestBase):
    def test_like_ok_then_toggle_off(self):
        """点赞：第一次 liked=true 计数 1，再点一次取消，liked=false 计数 0。"""
        response = self._post_like(self.q_b1.id, raw=self.raw_a)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {"discussion_id": self.q_b1.id, "liked": True, "like_count": 1})
        response = self._post_like(self.q_b1.id, raw=self.raw_a)
        self.assertEqual(response.json(), {"discussion_id": self.q_b1.id, "liked": False, "like_count": 0})

    def test_like_reply_ok(self):
        response = self._post_like(self.r_a1.id, raw=self.raw_b)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["like_count"], 1)

    def test_like_two_students_count_two(self):
        """两人各点一次：计数 2，一人一条不重复计。"""
        self._post_like(self.q_b1.id, raw=self.raw_a)
        response = self._post_like(self.q_b1.id, raw=self.raw_b)
        self.assertEqual(response.json()["like_count"], 2)

    def test_like_missing_404(self):
        self.assertEqual(self._post_like(999999).status_code, 404)

    def test_like_no_token_401(self):
        response = self.client.post(
            self._like_url(self.q_b1.id),
            data=json.dumps({}),
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 401)

    def test_like_teacher_403(self):
        """教师不能点赞：教师的认可是置顶，不是点赞。"""
        self.assertEqual(self._post_like(self.q_b1.id, raw=self.raw_teacher).status_code, 403)


class DiscussionPinTests(DiscussionTestBase):
    def test_pin_ok_and_unpin(self):
        """置顶：pinned=true 后 is_pinned 真、pinned_at 有值；取消后复位。"""
        response = self._post_pin(self.q_b1.id, pinned=True)
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.json()["is_pinned"])
        self.assertIsNotNone(response.json()["pinned_at"])
        response = self._post_pin(self.q_b1.id, pinned=False)
        self.assertFalse(response.json()["is_pinned"])
        self.assertIsNone(response.json()["pinned_at"])

    def test_pin_student_403(self):
        self.assertEqual(self._post_pin(self.q_b1.id, raw=self.raw_a, pinned=True).status_code, 403)

    def test_pin_reply_400(self):
        """置顶回复：400，只能置顶问题。"""
        self.assertEqual(self._post_pin(self.r_a1.id, pinned=True).status_code, 400)

    def test_pin_missing_404(self):
        self.assertEqual(self._post_pin(999999, pinned=True).status_code, 404)

    def test_pin_no_token_401(self):
        response = self.client.post(
            self._pin_url(self.q_b1.id),
            data=json.dumps({"pinned": True}),
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 401)

    def test_pin_invalid_pinned_400(self):
        for bad in ("yes", 1, None):
            with self.subTest(bad=bad):
                payload = {} if bad is None else {"pinned": bad}
                response = self.client.post(
                    self._pin_url(self.q_b1.id),
                    data=json.dumps(payload),
                    content_type="application/json",
                    **_auth(self.raw_teacher),
                )
                self.assertEqual(response.status_code, 400)


class DiscussionListTests(DiscussionTestBase):
    def test_list_only_this_episode(self):
        """按集列出：只返回该课程该集的问题，别集的问题不在里面。"""
        response = self._get_list(course_key=COURSE, episode_number=37)
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertEqual(data["total"], 2)
        self.assertEqual({q["discussion_id"] for q in data["questions"]}, {self.q_a1.id, self.q_b1.id})
        self.assertEqual(data["unanswered_count"], 1)

    def test_list_default_order_newest_first(self):
        """默认顺序：新的问题在上面（q_b1 比 q_a1 晚建）。"""
        data = self._get_list(course_key=COURSE, episode_number=37).json()
        self.assertEqual(
            [q["discussion_id"] for q in data["questions"]], [self.q_b1.id, self.q_a1.id],
        )

    def test_list_pinned_first(self):
        """置顶优先：把较早的 q_a1 置顶后，它排到最上面。"""
        self._post_pin(self.q_a1.id, pinned=True)
        data = self._get_list(course_key=COURSE, episode_number=37).json()
        self.assertEqual(data["questions"][0]["discussion_id"], self.q_a1.id)
        self.assertTrue(data["questions"][0]["is_pinned"])

    def test_list_nested_replies_oldest_first(self):
        """回复嵌套在问题下，按时间正序；reply_count 与 replies 一致。"""
        self._post_reply(self.q_b1.id, self.raw_b, "乙自己补充一句。")
        self._post_reply(self.q_b1.id, self.raw_a, "甲再回一句。")
        data = self._get_list(course_key=COURSE, episode_number=37).json()
        target = next(q for q in data["questions"] if q["discussion_id"] == self.q_b1.id)
        self.assertEqual(target["reply_count"], 2)
        self.assertEqual(
            [r["content"] for r in target["replies"]], ["乙自己补充一句。", "甲再回一句。"],
        )

    def test_list_liked_by_me(self):
        """liked_by_me：乙点过赞的 q_a2，乙看是 true，甲看是 false。"""
        data = self._get_list(raw=self.raw_b, course_key=COURSE2, episode_number=5).json()
        self.assertEqual(data["questions"][0]["like_count"], 1)
        self.assertTrue(data["questions"][0]["liked_by_me"])
        data = self._get_list(raw=self.raw_a, course_key=COURSE2, episode_number=5).json()
        self.assertFalse(data["questions"][0]["liked_by_me"])

    def test_list_teacher_can_read(self):
        """教师也能按集列出（答疑前要先看到问题）。"""
        response = self._get_list(raw=self.raw_teacher, course_key=COURSE, episode_number=37)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["total"], 2)

    def test_list_missing_params_400(self):
        self.assertEqual(self._get_list(episode_number=37).status_code, 400)
        self.assertEqual(self._get_list(course_key=COURSE).status_code, 400)
        self.assertEqual(self._get_list(course_key=COURSE, episode_number="第37集").status_code, 400)

    def test_list_no_token_401(self):
        self.assertEqual(self.client.get(self.list_url).status_code, 401)


class DiscussionUnansweredTests(DiscussionTestBase):
    def test_unanswered_teacher_list_asc(self):
        """未答列表：只有 0 回复的问题，按提问时间正序（先问的在上面）。"""
        response = self._get_unanswered()
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertEqual(data["total"], 2)
        self.assertEqual(
            [q["discussion_id"] for q in data["questions"]], [self.q_a2.id, self.q_b1.id],
        )
        self.assertNotIn(self.q_a1.id, {q["discussion_id"] for q in data["questions"]})

    def test_unanswered_after_reply_drops_out(self):
        """问了有人回就不再是未答：教师回了 q_b1 后，未答只剩 q_a2。"""
        self._post_reply(self.q_b1.id, self.raw_teacher, "教师回乙。")
        data = self._get_unanswered().json()
        self.assertEqual(data["total"], 1)
        self.assertEqual(data["questions"][0]["discussion_id"], self.q_a2.id)

    def test_unanswered_student_reply_drops_out(self):
        """同学回了也算已答（不只教师回才算）。"""
        self._post_reply(self.q_b1.id, self.raw_a, "同学回乙。")
        data = self._get_unanswered().json()
        self.assertEqual(data["total"], 1)
        self.assertEqual(data["questions"][0]["discussion_id"], self.q_a2.id)

    def test_unanswered_filter_by_course(self):
        data = self._get_unanswered(course_key=COURSE).json()
        self.assertEqual(data["total"], 1)
        self.assertEqual(data["questions"][0]["discussion_id"], self.q_b1.id)
        data = self._get_unanswered(course_key=COURSE2).json()
        self.assertEqual(data["total"], 1)
        self.assertEqual(data["questions"][0]["discussion_id"], self.q_a2.id)

    def test_unanswered_filter_by_episode(self):
        data = self._get_unanswered(episode_number=5).json()
        self.assertEqual(data["total"], 1)
        self.assertEqual(data["questions"][0]["discussion_id"], self.q_a2.id)

    def test_unanswered_student_403(self):
        self.assertEqual(self._get_unanswered(raw=self.raw_a).status_code, 403)

    def test_unanswered_no_token_401(self):
        self.assertEqual(self.client.get(self.unanswered_url).status_code, 401)


class DiscussionDetailTests(DiscussionTestBase):
    def test_detail_question_with_replies(self):
        """单条读问题：带嵌套回复与 reply_count。"""
        response = self.client.get(self._detail_url(self.q_a1.id), **_auth(self.raw_a))
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertEqual(data["discussion_id"], self.q_a1.id)
        self.assertEqual(data["reply_count"], 1)
        self.assertEqual(len(data["replies"]), 1)
        self.assertEqual(data["replies"][0]["discussion_id"], self.r_a1.id)
        self.assertEqual(data["replies"][0]["author_kind"], "teacher")

    def test_detail_reply_plain(self):
        """单条读回复：只返回该条，不嵌套。"""
        response = self.client.get(self._detail_url(self.r_a1.id), **_auth(self.raw_a))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["parent_id"], self.q_a1.id)

    def test_detail_missing_404(self):
        response = self.client.get(self._detail_url(999999), **_auth(self.raw_a))
        self.assertEqual(response.status_code, 404)

    def test_detail_no_token_401(self):
        self.assertEqual(self.client.get(self._detail_url(self.q_a1.id)).status_code, 401)
