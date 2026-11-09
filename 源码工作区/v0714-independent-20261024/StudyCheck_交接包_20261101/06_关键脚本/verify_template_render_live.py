"""Read-only check that the teacher page renders and carries the data-source labels."""

import os
import sys
from unittest.mock import patch

sys.path.insert(0, "/srv/studycheck/current/cloud_services/homework_web")
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "homework_web.settings")
import django
django.setup()
from django.test import RequestFactory, override_settings
from pathlib import Path
from dashboard import personal_lineage

root = Path("/srv/studycheck/runtime/data")
with override_settings(REVIEW_DATABASE_PATH=root / "review_results.sqlite3",
                       PERSONAL_LINEAGE_MANIFEST_PATH=root / "personal_episode_lineage.json",
                       PERSONAL_LINEAGE_SCHEDULE_PATH=root / "personal_episode_schedule.sqlite3"):
    with patch.object(personal_lineage, "role_for_user", return_value="admin"):
        request = RequestFactory().get("/teacher/personal-lineage/")
        request.user = object()
        context = personal_lineage._build(request)
        template = "dashboard/personal_lineage.html"

from django.template.loader import render_to_string
request = RequestFactory().get("/teacher/personal-lineage/")
request.user = object()
html = render_to_string(template, {**context, "request": request})
checks = {
    "统计截止": "统计截止" in html,
    "数据源": "数据源" in html,
    "自报基线来自《视频自学进度统计表》": "视频自学进度统计表" in html,
    "口径不可替代": "不能互相替代" in html,
    "云端无记录不等于没有学习": "云端无记录不等于没有学习" in html,
    "待启用(日期未启用)": "待启用" in html,
    "无虚构每日欠账(超前/差列为破折号)": "—" in html,
    "79行学生记录": html.count("result-table__primary") == 79,
}
print(f"template={template}")
for name, ok in checks.items():
    print(f"  {'OK ' if ok else 'FAIL'} {name}")
print("RENDER_OK" if all(checks.values()) else "RENDER_PROBLEMS")
