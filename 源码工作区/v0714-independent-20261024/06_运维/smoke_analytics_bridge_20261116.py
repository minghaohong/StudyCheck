import os
import sys

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "homework_web.settings")
sys.path.insert(0, os.getcwd())

import django
django.setup()

from django.contrib.auth import get_user_model
from django.test import Client

user = get_user_model().objects.filter(is_active=True, profile__role__in=("teacher", "admin")).first()
if user is None:
    raise SystemExit("NO_TEACHER")
client = Client()
client.force_login(user)
page = client.get("/teacher/advanced-analytics/", HTTP_HOST="xn--0trse316ksta.top")
options = client.get("/teacher/advanced-analytics/api/v1/teacher/homework-analytics/options", HTTP_HOST="xn--0trse316ksta.top")
print({
    "page_status": page.status_code,
    "page_has_title": "StudyCheck" in page.content.decode("utf-8"),
    "options_status": options.status_code,
    "options_is_json": options.headers.get("Content-Type", "").startswith("application/json"),
})
