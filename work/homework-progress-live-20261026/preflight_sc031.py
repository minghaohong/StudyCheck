"""Read-only candidate release preflight against production databases."""
import json
import os

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "homework_web.settings")
import django  # noqa: E402
django.setup()

from django.test import RequestFactory  # noqa: E402
from accounts.models import Profile  # noqa: E402
from dashboard.progress import (  # noqa: E402
    V11_FREE_FIRST_WEEK_TITLE, homework_progress_page, imported_homework_progress,
)

admin = Profile.objects.filter(role=Profile.Role.ADMIN).select_related("user").first()
assert admin is not None
factory = RequestFactory()
params = {"assignment_name": V11_FREE_FIRST_WEEK_TITLE, "school_name": "广州新华学院"}
request = factory.get("/teacher/api/imported-homework-progress", params)
request.user = admin.user
response = imported_homework_progress(request)
payload = json.loads(response.content)
assert response.status_code == 200, payload
students = {item["student_name"]: item for item in payload["items"]}
assert students["许炜昊"]["video"]["completed"] == 1, students.get("许炜昊")
assert students["许炜昊"]["video"]["total"] == 121
page_request = factory.get("/teacher/homework-progress/", dict(params, mode="imported"))
page_request.user = admin.user
page = homework_progress_page(page_request)
assert page.status_code == 200
assert "已看完" in page.content.decode("utf-8")
assert "progress-meter" in page.content.decode("utf-8")
denied_request = factory.get("/teacher/api/imported-homework-progress", dict(params, school_name="__forbidden_school__"))
teacher = Profile.objects.filter(role=Profile.Role.TEACHER, user__is_superuser=False).select_related("user").first()
if teacher is not None:
    denied_request.user = teacher.user
    denied_status = imported_homework_progress(denied_request).status_code
else:
    denied_status = "not_tested_no_teacher_profile"
print(json.dumps({
    "api_status": response.status_code,
    "page_status": page.status_code,
    "cross_school_status": denied_status,
    "student_count": payload["total"],
    "video_states": {name: {
        "status": item["video"]["status"],
        "completed": item["video"]["completed"],
        "total": item["video"]["total"],
        "homework_filled_count": item["video"].get("homework_filled_count"),
    } for name, item in students.items()},
}, ensure_ascii=False))
