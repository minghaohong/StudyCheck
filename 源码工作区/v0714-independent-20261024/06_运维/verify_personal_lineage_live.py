"""Read-only live data validation after personal lineage deployment."""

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


def main():
    root = Path("/srv/studycheck/runtime/data")
    with override_settings(REVIEW_DATABASE_PATH=root / "review_results.sqlite3",
                           PERSONAL_LINEAGE_MANIFEST_PATH=root / "personal_episode_lineage.json",
                           PERSONAL_LINEAGE_SCHEDULE_PATH=root / "personal_episode_schedule.sqlite3"):
        with patch.object(personal_lineage, "role_for_user", return_value="admin"):
            results = {}
            for label, expected_count, expected_target in (("计算机学习小组", 34, 5072), ("电子学习小组", 45, 2785)):
                request = RequestFactory().get("/teacher/api/personal-lineage", {"group": label})
                request.user = object()
                result = personal_lineage._build(request)
                assert result["ok"], result
                assert result["summary"]["people"] == expected_count, result["summary"]
                assert result["summary"]["target"] == expected_target, result["summary"]
                assert all(row["pacing"]["active"] is False for row in result["students"])
                results[label] = result["summary"]
            print(json.dumps(results, ensure_ascii=False))


if __name__ == "__main__":
    main()
