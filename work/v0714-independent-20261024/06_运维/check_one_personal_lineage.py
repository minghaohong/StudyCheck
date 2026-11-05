"""Read one student's live personal-lineage summary without changing data."""

import json
import os
import sys
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, "/srv/studycheck/current/cloud_services/homework_web")
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "homework_web.settings")

import django

django.setup()

from django.test import RequestFactory, override_settings
from dashboard import personal_lineage


name = sys.argv[1]
root = Path("/srv/studycheck/runtime/data")
with override_settings(
    REVIEW_DATABASE_PATH=root / "review_results.sqlite3",
    PERSONAL_LINEAGE_MANIFEST_PATH=root / "personal_episode_lineage.json",
    PERSONAL_LINEAGE_SCHEDULE_PATH=root / "personal_episode_schedule.sqlite3",
):
    with patch.object(personal_lineage, "role_for_user", return_value="admin"):
        request = RequestFactory().get("/teacher/api/personal-lineage", {"name": name})
        request.user = object()
        print(json.dumps(personal_lineage._build(request), ensure_ascii=False, indent=2))
