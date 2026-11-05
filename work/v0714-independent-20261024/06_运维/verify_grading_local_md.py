"""Read-only deployment check for the teacher grading assignment picker."""

import os
import sys
from collections import Counter

sys.path.insert(0, os.getcwd())

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "homework_web.settings")

import django

django.setup()

from dashboard.grading import build_queue
from dashboard.models import Assignment
from dashboard.review_repository import list_latest_records
from dashboard.views import _teacher_operations_context
from dashboard.analytics import build_analytics
from django.conf import settings

data = build_queue(state="all")
published = set(Assignment.objects.values_list("assignment_id", flat=True))
options = data.get("assignment_options", [])
duplicate_titles = {title: count for title, count in Counter(title for _, title, _ in options).items() if count > 1}
print(
    f"queue_ok={data['ok']} records={data['stats']['all']} "
    f"assignment_options={len(options)} "
    f"local_md_options={sum(key not in published for key, _, _ in options)}"
)
print(f"duplicate_titles={duplicate_titles}")
local_keys = [key for key, _, _ in options if key not in published]
if local_keys:
    completion = _teacher_operations_context(
        list_latest_records(settings.REVIEW_DATABASE_PATH),
        selected_assignment=local_keys[0],
    )
    print(
        f"local_completion_scope={completion['roster_scope']['mode']} "
        f"completed={len(completion['completed'])} "
        f"roster={completion['roster_total']}"
    )
    analytics = build_analytics(assignment_key=local_keys[0])
    print(
        f"analytics_local_selectable="
        f"{local_keys[0] in {item['key'] for item in analytics['options']['assignments']}} "
        f"analytics_submitted={analytics['summary']['submitted_count']}"
    )
