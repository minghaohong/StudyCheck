import os
import sys

root = "/srv/studycheck/current/cloud_services/homework_web"
sys.path.insert(0, root)
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "homework_web.settings")
os.environ["DJANGO_DATABASE_PATH"] = "/srv/studycheck/runtime/data/accounts.sqlite3"
import django
django.setup()

from django.contrib.auth import get_user_model
from accounts.models import Profile

for profile in Profile.objects.filter(role=Profile.Role.STUDENT, school_name="广州理工学院").select_related("user").order_by("id")[:30]:
    groups = list(profile.user.student_groups.values_list("name", flat=True)) if hasattr(profile.user, "student_groups") else []
    print(profile.id, profile.user.username, profile.student_name, profile.school_name, groups)
