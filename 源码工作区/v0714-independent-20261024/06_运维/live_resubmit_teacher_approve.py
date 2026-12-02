"""Exercise the real Django teacher approval view for one known QA request."""

import os
import sys

sys.path.insert(0, "/srv/studycheck/current/cloud_services/homework_web")
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "homework_web.settings")
import django  # noqa: E402

django.setup()

from django.conf import settings  # noqa: E402
from django.contrib.auth import get_user_model  # noqa: E402
from django.test import Client  # noqa: E402
from accounts.models import Profile  # noqa: E402
from dashboard import resubmit_store  # noqa: E402


request_id = sys.argv[1]
item = next((row for row in resubmit_store.list_requests(settings.REVIEW_DATABASE_PATH, status="all") if row["request_id"] == request_id), None)
if not item or not item["student_name"].startswith("StudyCheck补交联测-") or item["assignment_key"] != "QA-V10-DAY05-L083":
    raise SystemExit("QA request target mismatch")
if item["status"] != "pending":
    raise SystemExit("QA request is not pending")
teacher = get_user_model().objects.filter(profile__role__in=[Profile.Role.TEACHER, Profile.Role.ADMIN]).first()
if teacher is None:
    raise SystemExit("No teacher account exists")
client = Client(HTTP_HOST="xn--0trse316ksta.top")
client.force_login(teacher)
queue = client.get("/teacher/resubmit-requests/")
if queue.status_code != 200 or request_id not in queue.content.decode("utf-8"):
    raise SystemExit(f"Teacher queue did not display QA request: HTTP {queue.status_code}")
response = client.post(
    f"/teacher/resubmit-requests/{request_id}/decide/",
    {"decision": "approved", "teacher_note": "仅联测：验证 20 分钟补交窗口"},
)
approved = next((row for row in resubmit_store.list_requests(settings.REVIEW_DATABASE_PATH, status="all") if row["request_id"] == request_id), None)
if response.status_code != 302 or not approved or approved["status"] != "approved":
    raise SystemExit(f"Teacher approval failed: HTTP {response.status_code}")
print(f"TEACHER_APPROVED request_id={request_id} window_index={approved['window_index']}")
