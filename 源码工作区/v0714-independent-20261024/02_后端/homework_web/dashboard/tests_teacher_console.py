# -*- coding: utf-8 -*-
"""教师后台 T1/T2/T3（2026-12-06，针对 HEAD 8dc10ad 重写）。

来源：2026-10-26 教师后台 UI 修复报告 + 2026-12-03 逐项核对记录。
核对结论是报告那套改动不在当前树内，但日期排序与完成矩阵已由
selectors.py 另一套实现满足；只剩三处非重叠缺口，本文件锁定这三处：

- T1：30 秒定时刷新不得吃掉正在提交的 POST 表单。HEAD 已有
  postInProgress/isEditing 的部分让行，但 postInProgress 一旦置位
  永不复位（未导航的提交会让自动刷新永久停摆），且焦点让行只认
  文本输入、不认刷新区内的按钮焦点。本轮补上看门狗复位 + 提交后
  重同步 + 刷新区焦点门。
- T2：键盘可达的教师导航。原轮是 5 个主入口 + “更多管理”；
  2026-12-13 菜单收拢五组（作业/学生/批改/数据/设置）supersede
  该结构，复用 .nav-group 下拉样式，Enter/Space 开合、Esc 关闭、
  方向键导航，现有入口逐一归组不丢失（另加申领进度入口）。
- T3：跨视图计数一致性。首页 teacher_operations_context 与数据
  看板 build_analytics 在已发布作业（按学校 / 按分组）与本地
  导入作业三类场景下，目标人数 / 已提交 / 未提交必须一致。
  这三类在 HEAD 上已一致，本文件是回归锁；分歧场景（未选作业、
  指定学生、排除学生）见 VERIFICATION.md 的 open 项，不在此断言。

T1/T2 的测试在干净 HEAD 上失败、修复后通过；T3 的测试在干净
HEAD 上已通过（锁行为，不修口径）。浏览器人工验收与窄屏真机
实测仍是已知缺口，不在本文件里编造。
"""
import re
import tempfile
from pathlib import Path
from types import SimpleNamespace

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from accounts.models import Profile
from dashboard import views
from dashboard.analytics import build_analytics
from dashboard.models import Assignment, StudentGroup
from dashboard.tests import add_review, create_review_database

BACKEND = Path(__file__).resolve().parents[1]

TEACHER_NAV_URLS = (
    "teacher-today",
    "teacher-groups",
    "teacher-dashboard",
    "teacher-grading",
    "teacher-resubmit-requests",
    "teacher-schedules",
    "teacher-analytics",
    "teacher-homework-progress",
    "teacher-v11-group-progress",
    "teacher-reports",
    "teacher-assignments",
    "teacher-students",
    "teacher-notifications",
    "teacher-settings",
)

def fake_record(**kwargs):
    base = {
        "school_name": "示例学校",
        "student_name": "张三",
        "assignment_name": "光学作业",
        "assignment_key": "optics-01",
        "learning_day_key": "day01",
        "learning_day_label": "第 1 天",
        "score": 90,
        "max_score": 100,
    }
    base.update(kwargs)
    return SimpleNamespace(**base)


class ConsoleBase(TestCase):
    """教师 + 3 名同校学生 + 一个全员分组 + 一份空评审库。"""

    def setUp(self):
        user_model = get_user_model()
        self.teacher = user_model.objects.create_user("t_teacher", password="ExamplePass2026!")
        self.teacher.profile.role = Profile.Role.TEACHER
        self.teacher.profile.school_name = "示例学校"
        self.teacher.profile.save()
        self.students = {}
        for index, name in enumerate(("张三", "李四", "王五")):
            user = user_model.objects.create_user("t_stu_%d" % index, password="ExamplePass2026!")
            user.profile.role = Profile.Role.STUDENT
            user.profile.school_name = "示例学校"
            user.profile.student_name = name
            user.profile.save()
            self.students[name] = user.profile
        self.group = StudentGroup.objects.create(
            name="一班", school_name="示例学校", created_by=self.teacher
        )
        self.group.members.add(*[profile.pk for profile in self.students.values()])
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.review_db = Path(self.tmp.name) / "review_results.sqlite3"
        create_review_database(self.review_db)
        overrides = self.settings(REVIEW_DATABASE_PATH=self.review_db)
        overrides.enable()
        self.addCleanup(overrides.disable)

    def seed_reviews(self, rows):
        for row in rows:
            add_review(self.review_db, **row)

    def make_assignment(self, title, with_group=False):
        assignment = Assignment.objects.create(
            title=title, school_name="示例学校",
            status=Assignment.Status.PUBLISHED, created_by=self.teacher,
        )
        if with_group:
            assignment.target_groups.add(self.group)
        return assignment

    def dashboard_html(self, **params):
        self.client.force_login(self.teacher)
        response = self.client.get(reverse("teacher-dashboard"), params)
        self.assertEqual(response.status_code, 200)
        return response.content.decode("utf-8")

    def analytics_html(self, **params):
        self.client.force_login(self.teacher)
        response = self.client.get(reverse("teacher-analytics"), params)
        self.assertEqual(response.status_code, 200)
        return response.content.decode("utf-8")


def _int_after(html, pattern):
    match = re.search(pattern, html)
    assert match is not None, "pattern not found: %s" % pattern
    return int(match.group(1))


class AutoRefreshYieldTests(ConsoleBase):
    """T1：定时刷新给 POST 提交与刷新区焦点让行。"""

    def test_post_submit_flag_is_reset_by_watchdog(self):
        """提交置位后必须有复位路径，不能锁死自动刷新。"""
        html = self.dashboard_html()
        self.assertIn("postInProgress = true", html)
        self.assertIn("postSubmitTimer", html)
        self.assertIn("clearTimeout(postSubmitTimer)", html)
        self.assertIn("postInProgress = false", html)
        # 复位后立即重同步一次（提交后刷新），不是只清标志。
        self.assertIn("syncData();", html)

    def test_live_region_focus_blocks_refresh(self):
        """焦点在任一刷新区内（包括提交按钮上）时整轮刷新跳过。"""
        html = self.dashboard_html()
        self.assertIn("liveRegionHasFocus", html)
        # 入口与取数后两处都必须过同一个门，只锁一处等于没锁。
        self.assertEqual(html.count("refreshBlocked()"), 2)

    def test_auto_refresh_timer_still_present(self):
        html = self.dashboard_html()
        self.assertIn("window.setInterval(syncData, intervalMs)", html)
        self.assertIn("isEditing()", html)

    def test_reminder_post_form_lives_inside_live_region(self):
        """提醒 POST 表单在刷新区内，焦点门与提交门才有意义。"""
        assignment = self.make_assignment("光学作业")
        key = assignment.assignment_id
        self.seed_reviews([
            {"student_name": "张三", "assignment_key": key},
            {"student_name": "李四", "assignment_key": key},
        ])
        html = self.dashboard_html()
        self.assertIn(reverse("teacher-reminder-send"), html)
        self.assertLess(
            html.index('id="teacher-live-operations"'),
            html.index(reverse("teacher-reminder-send")),
        )


class MoreManagementMenuTests(ConsoleBase):
    """T2：键盘可达的教师导航五组（2026-12-13 收拢，supersede 更多管理）。"""

    GROUPS = (
        ("nav-group-homework", "作业"),
        ("nav-group-students", "学生"),
        ("nav-group-grading", "批改"),
        ("nav-group-data", "数据"),
        ("nav-group-settings", "设置"),
    )

    def test_five_groups_render_with_keyboard_hooks(self):
        html = self.dashboard_html()
        for group_id, label in self.GROUPS:
            self.assertIn('id="%s"' % group_id, html)
            self.assertIn('id="%s-button"' % group_id, html)
            self.assertIn('aria-controls="%s-menu"' % group_id, html)
            self.assertIn('id="%s-menu"' % group_id, html)
            self.assertIn(">%s</summary>" % label, html)
        self.assertIn('aria-haspopup="true"', html)
        self.assertIn('aria-expanded="false"', html)
        self.assertIn('role="menu"', html)
        self.assertIn('role="menuitem"', html)
        self.assertNotIn("更多管理", html)
        self.assertIn('document.querySelectorAll(".nav-group")', html)
        for key in ("Escape", "ArrowDown", "ArrowUp"):
            self.assertIn('"%s"' % key, html)

    def test_all_teacher_links_still_present(self):
        """重组导航不得丢入口：14 个教师链接 + 申领进度全在 DOM 里。"""
        html = self.dashboard_html()
        for name in TEACHER_NAV_URLS:
            self.assertIn(reverse(name), html, "missing nav link: %s" % name)
        self.assertIn(reverse("teacher-library-progress"), html)

    def test_links_live_inside_their_groups(self):
        html = self.dashboard_html()
        # 只在导航段内定位：品牌链接与页面正文也会出现同样的 href
        # （如 /teacher/），全页 index 会认错组。
        nav = html[html.index('id="nav-group-homework"'):]
        nav = nav[:nav.index("</nav>")]
        positions = {
            group_id: nav.index('id="%s-menu"' % group_id)
            for group_id, _label in self.GROUPS
        }
        ordered = [positions[group_id] for group_id, _label in self.GROUPS]

        def group_of(url_name):
            at = nav.index('href="%s"' % reverse(url_name))
            owner = None
            for (group_id, _label), menu_at in zip(self.GROUPS, ordered):
                if at > menu_at:
                    owner = group_id
            return owner

        self.assertEqual(group_of("teacher-assignments"), "nav-group-homework")
        self.assertEqual(group_of("teacher-homework-progress"), "nav-group-homework")
        self.assertEqual(group_of("teacher-library-progress"), "nav-group-homework")
        self.assertEqual(group_of("teacher-students"), "nav-group-students")
        self.assertEqual(group_of("teacher-groups"), "nav-group-students")
        self.assertEqual(group_of("teacher-schedules"), "nav-group-students")
        self.assertEqual(group_of("teacher-dashboard"), "nav-group-grading")
        self.assertEqual(group_of("teacher-grading"), "nav-group-grading")
        self.assertEqual(group_of("teacher-resubmit-requests"), "nav-group-grading")
        self.assertEqual(group_of("teacher-today"), "nav-group-data")
        self.assertEqual(group_of("teacher-analytics"), "nav-group-data")
        self.assertEqual(group_of("teacher-reports"), "nav-group-data")
        self.assertEqual(group_of("teacher-settings"), "nav-group-settings")

    def test_staff_links_live_inside_groups(self):
        self.teacher.is_staff = True
        self.teacher.save()
        html = self.dashboard_html()
        settings_at = html.index('id="nav-group-settings-menu"')
        self.assertGreater(html.index(reverse("account-manage")), settings_at)
        homework_at = html.index('id="nav-group-homework-menu"')
        students_at = html.index('id="nav-group-students-menu"')
        upload_at = html.index(reverse("collaboration-upload"))
        self.assertGreater(upload_at, homework_at)
        self.assertLess(upload_at, students_at)

    def test_non_staff_teacher_sees_no_staff_links(self):
        html = self.dashboard_html()
        self.assertNotIn(reverse("account-manage"), html)
        self.assertNotIn(reverse("collaboration-upload"), html)

    def test_students_and_guests_see_no_teacher_nav(self):
        student = self.students["张三"].user
        self.client.force_login(student)
        response = self.client.get(reverse("student-dashboard"))
        self.assertEqual(response.status_code, 200)
        student_html = response.content.decode("utf-8")
        self.assertNotIn('id="nav-group-homework"', student_html)
        self.assertNotIn("申领进度", student_html)
        self.client.logout()
        response = self.client.get(reverse("login"))
        self.assertEqual(response.status_code, 200)
        login_html = response.content.decode("utf-8")
        self.assertNotIn('id="nav-group-homework"', login_html)
        self.assertNotIn("申领进度", login_html)

    def test_nav_css_covers_desktop_and_narrow(self):
        css = (BACKEND / "static" / "css" / "homework-web.css").read_text(encoding="utf-8")
        # 桌面：最后一组（设置）菜单贴右边缘开，不向右溢出。
        self.assertIn(".nav-group--more .nav-group__menu { left: auto; right: 0; }", css)
        # 窄屏：菜单流内展开（base.html 内联样式覆盖全部五组）。
        self.assertIn(".nav-group { position: static; width: 100%; }", css)
        html = self.dashboard_html()
        self.assertIn(
            ".nav-group__menu { position: static; width: 100%; min-width: 0; box-shadow: none; }",
            html,
        )


class CrossViewCountConsistencyTests(ConsoleBase):
    """T3：同一作业，首页与数据看板的计数一致。

    口径约定（待产品拍板，见 VERIFICATION.md）：只在“已选作业”
    时断言一致；未选作业时首页按全部在读学生、看板按有记录的
    学生，分母本来就不同，不在此断言。指定学生 / 排除学生两处
    两套实现仍各算各的，同样不在此断言。
    """

    def _compare_builders(self, fake_records, key, review_rows):
        ops = views._teacher_operations_context(fake_records, selected_assignment=key)
        self.seed_reviews(review_rows)
        with self.settings(REVIEW_DATABASE_PATH=self.review_db):
            ana = build_analytics(assignment_key=key)
        self.assertEqual(ops["roster_total"], ana["summary"]["target_count"])
        self.assertEqual(len(ops["completed"]), ana["summary"]["submitted_count"])
        self.assertEqual(len(ops["missing"]), ana["summary"]["missing_count"])
        return ops, ana

    def _compare_pages(self, key):
        dash = self.dashboard_html()
        ana = self.analytics_html(assignment=key)
        dash_done = _int_after(dash, r"<span>已完成学生</span><strong>(\d+)</strong>")
        dash_missing = _int_after(dash, r"<span>待完成学生</span><strong>(\d+)</strong>")
        ana_target = _int_after(ana, r"<small>目标学生</small><strong>(\d+)</strong>")
        ana_done = _int_after(ana, r"<small>已提交</small><strong>(\d+)</strong>")
        self.assertEqual(dash_done, ana_done)
        self.assertEqual(dash_done + dash_missing, ana_target)

    def test_school_scope_counts_agree(self):
        """按学校发布：3 人目标，张三/李四已交、王五未交。"""
        assignment = self.make_assignment("光学作业")
        key = assignment.assignment_id
        fake = [
            fake_record(student_name="张三", assignment_key=key),
            fake_record(student_name="李四", assignment_key=key),
            fake_record(student_name="李四", assignment_key=key,
                        learning_day_key="day02", learning_day_label="第 2 天"),
        ]
        rows = [
            {"student_name": "张三", "assignment_key": key},
            {"student_name": "李四", "assignment_key": key},
            {"student_name": "李四", "assignment_key": key,
             "learning_day_key": "day02", "learning_day_label": "第 2 天"},
        ]
        ops, _ = self._compare_builders(fake, key, rows)
        self.assertEqual((ops["roster_total"], len(ops["completed"]), len(ops["missing"])), (3, 2, 1))
        self._compare_pages(key)

    def test_group_scope_counts_agree(self):
        """按分组发布：同一组 3 人，计数与按学校一致。"""
        assignment = self.make_assignment("光学作业", with_group=True)
        key = assignment.assignment_id
        fake = [
            fake_record(student_name="张三", assignment_key=key),
            fake_record(student_name="李四", assignment_key=key),
        ]
        rows = [
            {"student_name": "张三", "assignment_key": key},
            {"student_name": "李四", "assignment_key": key},
        ]
        ops, _ = self._compare_builders(fake, key, rows)
        self.assertEqual((ops["roster_total"], len(ops["completed"]), len(ops["missing"])), (3, 2, 1))
        self._compare_pages(key)

    def test_local_md_counts_agree(self):
        """本地导入作业（无发布记录）：两边都按已提交学校统计。"""
        fake = [
            fake_record(student_name="张三", assignment_name="本地作业", assignment_key="local-md-01"),
            fake_record(student_name="李四", assignment_name="本地作业", assignment_key="local-md-01"),
        ]
        rows = [
            {"student_name": "张三", "assignment_name": "本地作业", "assignment_key": "local-md-01"},
            {"student_name": "李四", "assignment_name": "本地作业", "assignment_key": "local-md-01"},
        ]
        ops = views._teacher_operations_context(fake, selected_assignment="")
        key = ops["selected_key"]
        self.seed_reviews(rows)
        with self.settings(REVIEW_DATABASE_PATH=self.review_db):
            ana = build_analytics(assignment_key=key)
        self.assertEqual(ops["roster_total"], ana["summary"]["target_count"])
        self.assertEqual(len(ops["completed"]), ana["summary"]["submitted_count"])
        self.assertEqual(len(ops["missing"]), ana["summary"]["missing_count"])
        self.assertEqual((ops["roster_total"], len(ops["completed"]), len(ops["missing"])), (3, 2, 1))
        self._compare_pages(key)
