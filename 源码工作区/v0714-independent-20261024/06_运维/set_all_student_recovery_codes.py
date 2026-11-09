"""Set one shared recovery code for every active student profile.

Existing cloud snapshots are preserved. Missing cloud-profile rows are created
with an empty snapshot. Teacher/admin accounts are intentionally excluded.
"""

from __future__ import annotations

import hashlib
import os
import sqlite3
import sys
from datetime import datetime

sys.path.insert(0, os.getcwd())
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "homework_web.settings")

import django

django.setup()

from accounts.models import Profile
from django.conf import settings


def identity_key(student_name: str, school_name: str) -> str:
    normalized = f"{school_name.strip().casefold()}\n{student_name.strip().casefold()}"
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()


def code_hash(key: str, code: str) -> str:
    return hashlib.sha256(f"{key}:{code.strip().upper()}".encode("utf-8")).hexdigest()


shared_code = os.environ["STUDYCHECK_SHARED_RECOVERY_CODE"].strip()
if len(shared_code) < 8:
    raise SystemExit("RECOVERY_CODE_TOO_SHORT")

students = list(
    Profile.objects.filter(role=Profile.Role.STUDENT, user__is_active=True)
    .select_related("user")
    .order_by("school_name", "student_name", "user__username")
)

identities: dict[str, tuple[str, str]] = {}
skipped: list[str] = []
for profile in students:
    name = (profile.student_name or "").strip()
    school = (profile.school_name or "").strip()
    if not name or not school:
        skipped.append(profile.user.username)
        continue
    identities[identity_key(name, school)] = (name, school)

now = datetime.now().astimezone().isoformat(timespec="seconds")
updated = 0
created = 0
with sqlite3.connect(settings.REVIEW_DATABASE_PATH) as connection:
    for key, (name, school) in identities.items():
        exists = connection.execute(
            "SELECT 1 FROM student_cloud_profiles WHERE identity_key = ?", (key,)
        ).fetchone()
        if exists:
            connection.execute(
                "UPDATE student_cloud_profiles SET recovery_code_hash = ? WHERE identity_key = ?",
                (code_hash(key, shared_code), key),
            )
            updated += 1
        else:
            connection.execute(
                "INSERT INTO student_cloud_profiles "
                "(identity_key, student_name, school_name, recovery_code_hash, snapshot_json, created_at, updated_at) "
                "VALUES (?, ?, ?, ?, '{}', ?, ?)",
                (key, name, school, code_hash(key, shared_code), now, now),
            )
            created += 1
    verified = sum(
        1
        for key in identities
        if connection.execute(
            "SELECT recovery_code_hash FROM student_cloud_profiles WHERE identity_key = ?", (key,)
        ).fetchone()[0] == code_hash(key, shared_code)
    )

print(f"active_student_accounts={len(students)}")
print(f"unique_valid_identities={len(identities)}")
print(f"updated_existing_cloud_profiles={updated}")
print(f"created_cloud_profiles={created}")
print(f"verified_shared_code={verified}")
print(f"skipped_missing_identity={len(skipped)}")
if skipped:
    print("skipped_usernames=" + ",".join(skipped))
