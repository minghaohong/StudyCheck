"""One-off, explicitly scoped afternoon review and school-group reconciliation.

Run with Django manage.py shell < this file. Dry-run by default; SC_APPLY=1 writes.
Never changes an existing teacher feedback or teacher score.
"""

import os
from collections import defaultdict

from django.conf import settings
from django.contrib.auth import get_user_model
from django.db import transaction

from accounts.models import Profile
from dashboard.grading import batch_decide
from dashboard.models import StudentGroup, TeacherFeedback
from dashboard.review_repository import get_submission_record, list_submission_versions


apply_changes = os.environ.get("SC_APPLY") == "1"
actor = get_user_model().objects.filter(is_superuser=True, is_active=True).order_by("id").first()
if actor is None:
    raise RuntimeError("No active superuser available for audit attribution")

# Only verified school/name pairs from the 2026-10-24 submission ledger.
reviews = {
    74: ("肖杨煜", "广东东软学院"),
    76: ("陈泓舟", "广州新华学院"),
    78: ("梁文铨", "广州工商学院"),
    79: ("张俊杰", "广东东软学院"),
    87: ("樊浩轩", "广州理工学院"),
    89: ("李洁梅", "广州工商学院"),
    92: ("黄子芸", "广州航海学院"),
    94: ("陈妍霏", "广东东软学院"),
    95: ("雷诗涵", "广州航海学院"),
    96: ("杨翔乐", "广东东软学院"),
}
group_students = [
    ("张俊杰", "广东东软学院"),
    ("肖杨煜", "广东东软学院"),
    ("樊浩轩", "广州理工学院"),
    ("李洁梅", "广州工商学院"),
    ("吕雨书", "广州新华学院"),
    ("梁文铨", "广州工商学院"),
    ("黄子芸", "广州航海学院"),
    ("陈泓舟", "广州新华学院"),
    ("雷诗涵", "广州航海学院"),
    ("杨翔乐", "广东东软学院"),
]

print("MODE", "APPLY" if apply_changes else "DRY_RUN", "ACTOR", actor.get_username())
planned = []
for review_id, (name, school) in reviews.items():
    result = get_submission_record(settings.REVIEW_DATABASE_PATH, str(review_id))
    if not result:
        raise RuntimeError(f"Missing review {review_id}")
    record, submission = result
    if (record.student_name, record.school_name) != (name, school):
        raise RuntimeError(f"Identity mismatch on {review_id}: {record.student_name}/{record.school_name}")
    if TeacherFeedback.objects.filter(review_record_id=review_id).exists():
        raise RuntimeError(f"Existing teacher feedback on {review_id}; abort without overwrite")
    versions = list_submission_versions(
        settings.REVIEW_DATABASE_PATH,
        school_name=school,
        assignment_key=record.assignment_key,
        student_id=record.student_id,
    ) if record.student_id else ()
    current = versions[-1] if versions else submission
    identifier = current.submission_id if current else str(review_id)
    version = current.version if current else 1
    planned.append((review_id, name, school, identifier, version))
    print("REVIEW", review_id, name, school, identifier, version, record.status)

for name, school in group_students:
    same_name = list(Profile.objects.filter(student_name=name).values_list("school_name", flat=True))
    print("GROUP", name, school, "existing_schools", same_name)
    if same_name and school not in same_name:
        raise RuntimeError(f"Conflicting school for {name}; abort")

if apply_changes:
    with transaction.atomic():
        for review_id, name, school, identifier, version in planned:
            # Recheck inside transaction; other teacher feedback must never be covered.
            if TeacherFeedback.objects.filter(review_record_id=review_id).exists():
                raise RuntimeError(f"Concurrent feedback on {review_id}")
            result = batch_decide(
                submission_ids=[identifier],
                payload={
                    "decision": "note",
                    "comment": "已阅：核对本次云端自查记录；未调整教师评分。",
                    "expected_versions": {identifier: version},
                },
                user=actor,
            )
            if result.get("succeeded") != 1:
                raise RuntimeError(f"Could not mark {review_id} read: {result}")
            print("MARKED_READ", review_id, name)

        by_school = defaultdict(list)
        for name, school in group_students:
            by_school[school].append(name)
        for school, names in by_school.items():
            group, _ = StudentGroup.objects.get_or_create(
                school_name=school,
                name="下午联测组",
                defaults={"description": "2026-10-24 下午联调测试学生", "created_by": actor},
            )
            for name in names:
                profile = Profile.objects.filter(school_name=school, student_name=name).first()
                if profile is None:
                    username = "sc_afternoon_20261024_" + str(group_students.index((name, school)) + 1).zfill(2)
                    if get_user_model().objects.filter(username=username).exists():
                        raise RuntimeError(f"Username collision: {username}")
                    user = get_user_model().objects.create(username=username, is_active=True)
                    user.set_unusable_password()
                    user.save(update_fields=["password"])
                    profile = user.profile
                    profile.role = Profile.Role.STUDENT
                    profile.school_name = school
                    profile.student_name = name
                    profile.save()
                    print("CREATED_PROFILE", name, school, username)
                group.members.add(profile)
                print("JOINED_GROUP", name, school, group.pk)

print("DONE", "applied" if apply_changes else "no writes")
