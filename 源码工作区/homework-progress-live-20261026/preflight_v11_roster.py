import json
import os
import sys

sys.path.insert(0, os.getcwd())

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "homework_web.settings")
import django
django.setup()

from django.contrib.auth import get_user_model
from django.test import RequestFactory
from django.urls import resolve
from django.core.exceptions import PermissionDenied
from accounts.models import Profile
from dashboard.roster_progress import v11_roster_page, v11_roster_progress

User = get_user_model()
admin = User.objects.filter(is_superuser=True).first() or User.objects.filter(is_staff=True).first()
assert admin, "No admin account for preflight"
factory = RequestFactory()
request = factory.get("/teacher/api/v11-group-progress")
request.user = admin
response = v11_roster_progress(request)
assert response.status_code == 200, response.content[:300]
payload = json.loads(response.content)
assert payload["total"] == 14, payload["total"]
assert payload["summary"]["required_videos_per_student"] == 121
assert payload["summary"]["progress_percent"] is None
assert all(item["roster_number"] != 1 for item in payload["items"])
assert all(item["video"]["completed"] is None for item in payload["items"] if item["video"]["status"] != "synced")
page_request = factory.get("/teacher/v11-group-progress/")
page_request.user = admin
page_request.resolver_match = resolve("/teacher/v11-group-progress/")
page = v11_roster_page(page_request)
assert page.status_code == 200
assert "自由安排作业组进度" in page.content.decode()
student = User.objects.filter(profile__role=Profile.Role.STUDENT, is_staff=False).first()
if student:
    student_request = factory.get("/teacher/api/v11-group-progress")
    student_request.user = student
    try:
        v11_roster_progress(student_request)
    except PermissionDenied:
        pass
    else:
        raise AssertionError("Student was not denied")
print(json.dumps({"total": payload["total"], "summary": payload["summary"],
                  "page_status": page.status_code, "student_denied": bool(student)}, ensure_ascii=False))
