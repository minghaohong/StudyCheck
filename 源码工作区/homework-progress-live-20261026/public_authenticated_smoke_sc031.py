"""Temporary admin session for public HTTP smoke; removes session on exit."""
import json
import os
import urllib.parse
import urllib.request

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "homework_web.settings")
import django  # noqa: E402
django.setup()

from django.test import Client  # noqa: E402
from accounts.models import Profile  # noqa: E402
from dashboard.progress import V11_FREE_FIRST_WEEK_TITLE  # noqa: E402

admin = Profile.objects.filter(role=Profile.Role.ADMIN, user__is_active=True).select_related("user").first()
assert admin is not None
client = Client()
client.force_login(admin.user)
cookie = client.cookies["sessionid"].value
base = "https://xn--0trse316ksta.top"
paths = [
    "/teacher/",
    "/teacher/assignments/",
    "/teacher/homework-progress/?" + urllib.parse.urlencode({
        "mode": "imported", "school_name": "广州新华学院",
        "assignment_name": V11_FREE_FIRST_WEEK_TITLE,
    }),
    "/teacher/api/imported-homework-progress?" + urllib.parse.urlencode({
        "school_name": "广州新华学院", "assignment_name": V11_FREE_FIRST_WEEK_TITLE,
    }),
]
try:
    results = []
    for path in paths:
        request = urllib.request.Request(base + path, headers={"Cookie": "sessionid=" + cookie})
        with urllib.request.urlopen(request, timeout=15) as response:
            body = response.read().decode("utf-8", errors="replace")
            status = response.status
        results.append({"path": path.split("?", 1)[0], "status": status,
                        "contains_student_progress": "已提交「" in body and "3 / 121" in body and "progress-meter" in body})
        assert status == 200, results
    assert results[2]["contains_student_progress"], results
    print(json.dumps(results, ensure_ascii=False))
finally:
    client.logout()
