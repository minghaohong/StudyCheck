# -*- coding: utf-8 -*-
"""v0.7.4 服务端「可上线」验收。

功能测试之外，这里锁的是**上线那一刻最容易翻车的东西**：

1. `/health/` 必须报告迁移已跑完、可选依赖齐全（缺一个就会静默降级）；
2. 教师页教师能开、学生开不了（权限边界）；
3. 新增的 CSS 必须真的在产品静态目录里（Caddy 从 `/var/www/studycheck-static` 读，
   少同步一次就白改）；
4. 更新清单字段必须齐（少一个 sha256 客户端就更新失败）；
5. 关键路由必须解析得出（改名/删路由会直接 500）。
"""

from __future__ import annotations

import json
import re
from pathlib import Path

from django.conf import settings
from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from accounts.models import Profile
# 路径来源见 `02_后端/homework_web/project_layout.py`：manage.py test 与联调运行器
# 两条入口都指向同一个 `03_前端`。
from project_layout import client_source_dir

CLIENT_SOURCE_DIR = client_source_dir()
MANIFEST_PATH = CLIENT_SOURCE_DIR / "update_manifest.json"
CSS_CANDIDATES = (
    Path(settings.BASE_DIR) / "static" / "css" / "homework-web.css",
    CLIENT_SOURCE_DIR / "web_desktop" / "static" / "css" / "homework-web.css",
)


class HealthEndpointTests(TestCase):
    def test_health_reports_ready_state(self):
        response = self.client.get("/health/")
        self.assertEqual(response.status_code, 200)
        payload = response.json()
        self.assertTrue(payload["ok"])
        self.assertFalse(payload["degraded"])
        self.assertEqual(payload["migrations"]["state"], "ok")
        self.assertEqual(payload["migrations"]["pending"], [])
        self.assertEqual(payload["dependencies"]["state"], "ok")
        self.assertEqual(payload["dependencies"]["missing"], [])

    def test_optional_dependencies_are_importable(self):
        """报表导出依赖 openpyxl；它一缺席，导出会静默退化成 CSV。"""
        try:
            import openpyxl  # noqa: F401
        except ImportError:  # pragma: no cover
            self.fail("openpyxl 未安装，报表导出会静默降级")


class RouteResolutionTests(TestCase):
    def test_key_routes_resolve(self):
        for name in ("health", "teacher-dashboard", "student-dashboard", "teacher-analytics"):
            with self.subTest(route=name):
                self.assertTrue(reverse(name).startswith("/"))


class TeacherPageAccessTests(TestCase):
    def setUp(self):
        user_model = get_user_model()
        self.teacher = user_model.objects.create_user("rt_teacher", password="ExamplePass2026!")
        self.teacher.profile.role = Profile.Role.TEACHER
        self.teacher.profile.school_name = "示例学校"
        self.teacher.profile.save()
        self.student = user_model.objects.create_user("rt_student", password="ExamplePass2026!")
        self.student.profile.role = Profile.Role.STUDENT
        self.student.profile.school_name = "示例学校"
        self.student.profile.student_name = "张三"
        self.student.profile.save()

    def test_teacher_can_open_dashboard(self):
        self.client.force_login(self.teacher)
        response = self.client.get(reverse("teacher-dashboard"))
        self.assertEqual(response.status_code, 200)

    def test_student_is_redirected_away_from_teacher_dashboard(self):
        self.client.force_login(self.student)
        response = self.client.get(reverse("teacher-dashboard"))
        self.assertIn(response.status_code, (302, 403))
        if response.status_code == 302:
            self.assertNotEqual(response["Location"], reverse("teacher-dashboard"))

    def test_anonymous_is_redirected_to_login(self):
        response = self.client.get(reverse("teacher-dashboard"))
        self.assertEqual(response.status_code, 302)


class StaticAssetTests(TestCase):
    def test_day_matrix_css_ships_with_the_product(self):
        found = [path for path in CSS_CANDIDATES if path.exists()]
        self.assertTrue(found, f"找不到 homework-web.css：{CSS_CANDIDATES}")
        css = found[0].read_text(encoding="utf-8")
        self.assertIn("day-matrix", css)
        self.assertIn("ops-panel--matrix", css)


class UpdateManifestTests(TestCase):
    """清单少一个字段，学生端就更新失败 —— 这条必须在上线前拦住。"""

    def test_manifest_is_complete_and_wellformed(self):
        self.assertTrue(MANIFEST_PATH.exists(), f"缺少更新清单：{MANIFEST_PATH}")
        payload = json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))

        self.assertTrue(re.fullmatch(r"\d+\.\d+\.\d+", str(payload.get("version") or "")))
        for key in ("download_url", "fallback_url", "file_name", "changelog"):
            self.assertTrue(str(payload.get(key) or "").strip(), f"清单缺少 {key}")

        sha = str(payload.get("sha256") or "").strip().lower()
        self.assertTrue(re.fullmatch(r"[0-9a-f]{64}", sha), "安装包 sha256 不合法")
        self.assertGreater(int(payload.get("file_size_bytes") or 0), 0, "安装包大小未填")

        # 热更新字段：缺了就会回落安装包流程（不算错，但要明确知道）
        portable_url = str(payload.get("portable_url") or "").strip()
        portable_sha = str(payload.get("portable_sha256") or "").strip().lower()
        self.assertTrue(portable_url, "清单未配置便携包地址，热更新不会生效")
        self.assertTrue(re.fullmatch(r"[0-9a-f]{64}", portable_sha), "便携包 sha256 不合法")
        self.assertGreater(int(payload.get("portable_size_bytes") or 0), 0, "便携包大小未填")

    def test_manifest_version_never_leads_client_version(self):
        """清单版本不得比源码新；落后是允许的（那是"抬版未发版"的正常窗口）。

        原断言要求两者**必须相等**，于是每次抬 `VERSION` 到正式发版之间这条必红，
        红久了就没人看——而真正会伤学生的是另一种：清单比源码新，客户端会被告知
        去下载一个还没构建出来的包。这里改成守真问题：
        · 清单版本 > 源码版本 → 失败；
        · 清单版本 = 源码版本 → 视为已发版，安装包字段必须齐全；
        · 清单版本 < 源码版本 → 允许（未发版），只记录不阻断。
        """
        version_file = MANIFEST_PATH.parent / "VERSION"
        self.assertTrue(version_file.exists())
        client_version = version_file.read_text(encoding="utf-8").strip()
        self.assertRegex(client_version, r"^\d+\.\d+\.\d+$")
        payload = json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))
        manifest_version = str(payload.get("version") or "")
        self.assertRegex(manifest_version, r"^\d+\.\d+\.\d+$")

        def as_tuple(text: str) -> tuple[int, ...]:
            return tuple(int(part) for part in text.split("."))

        self.assertLessEqual(
            as_tuple(manifest_version), as_tuple(client_version),
            f"清单版本 {manifest_version} 比源码 {client_version} 还新：客户端会去下载不存在的安装包",
        )
        if manifest_version == client_version:
            self.assertTrue(str(payload.get("file_name") or "").strip())
            self.assertTrue(str(payload.get("sha256") or "").strip())
