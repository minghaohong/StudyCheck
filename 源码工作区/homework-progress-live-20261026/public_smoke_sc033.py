"""Authenticated public HTTP smoke; temporary session is removed on exit."""
import json
import os
import sys
import urllib.error
import urllib.request

sys.path.insert(0, os.getcwd())
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "homework_web.settings")
import django
django.setup()

from django.test import Client
from accounts.models import Profile

admin = Profile.objects.filter(role=Profile.Role.ADMIN, user__is_active=True).select_related("user").first()
assert admin
client = Client()
client.force_login(admin.user)
cookie = client.cookies["sessionid"].value
base = "https://xn--0trse316ksta.top"
paths = ["/health/", "/teacher/", "/teacher/assignments/", "/teacher/homework-progress/",
         "/teacher/v11-group-progress/", "/teacher/api/v11-group-progress", "/static/css/homework-web.css"]
try:
    results = []
    for path in paths:
        request = urllib.request.Request(base + path, headers={"Cookie": "sessionid=" + cookie})
        with urllib.request.urlopen(request, timeout=20) as response:
            body = response.read().decode("utf-8", errors="replace")
            status = response.status
        assert status == 200, (path, status)
        if path == "/teacher/":
            assert all(label in body for label in ("提交处理", "进度与数据", "课程与学生", "系统与账号", "V11自由安排名单"))
            assert "homework-web.css?v=20261026-034" in body
        if path.endswith("/v11-group-progress/"):
            assert "自由安排作业组进度" in body and "吴奕枫" in body
        if path.endswith("/api/v11-group-progress"):
            payload = json.loads(body)
            assert payload["total"] == 14
            assert payload["summary"]["required_videos_per_student"] == 121
        if path.endswith("homework-web.css"):
            assert ".nav-group__menu" in body
        results.append({"path": path, "status": status})
    print(json.dumps(results, ensure_ascii=False))
finally:
    client.logout()
