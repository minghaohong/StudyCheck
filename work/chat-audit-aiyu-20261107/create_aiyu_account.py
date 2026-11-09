import hashlib
import os
import sqlite3
import sys
from pathlib import Path

database = Path("/srv/studycheck/runtime/data/accounts.sqlite3")
backup = Path("/srv/studycheck/backups/accounts-before-aiyu-20261107-2348.sqlite3")
if not backup.exists():
    source = sqlite3.connect(database)
    target = sqlite3.connect(backup)
    source.backup(target)
    target.close()
    source.close()

root = "/srv/studycheck/current/cloud_services/homework_web"
sys.path.insert(0, root)
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "homework_web.settings")
os.environ["DJANGO_DATABASE_PATH"] = str(database)

import django
django.setup()

from django.contrib.auth import get_user_model
from django.db import transaction
from accounts.models import Profile

school = "广州理工学院"
name = "艾昱"
username = "sc_" + hashlib.sha256(f"{school}|{name}".encode("utf-8")).hexdigest()[:20]

with transaction.atomic():
    user, created = get_user_model().objects.get_or_create(username=username)
    user.set_password("12345678")
    user.is_active = True
    user.save(update_fields=["password", "is_active"])
    profile, profile_created = Profile.objects.get_or_create(
        user=user,
        defaults={"role": Profile.Role.STUDENT, "school_name": school, "student_name": name},
    )
    profile.role = Profile.Role.STUDENT
    profile.school_name = school
    profile.student_name = name
    profile.save(update_fields=["role", "school_name", "student_name"])

print({
    "created": created,
    "profile_created": profile_created,
    "username": username,
    "school": profile.school_name,
    "name": profile.student_name,
    "role": profile.role,
    "active": user.is_active,
    "password_usable": user.has_usable_password(),
    "password_verified": user.check_password("12345678"),
    "backup": str(backup),
})
