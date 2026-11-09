"""Read-only verification of afternoon review and group operations."""

from django.conf import settings

from accounts.models import Profile
from dashboard.models import StudentGroup, TeacherFeedback
from dashboard.review_repository import list_latest_records

review_ids = [74, 76, 78, 79, 87, 89, 92, 94, 95, 96]
for review_id in review_ids:
    feedbacks = list(TeacherFeedback.objects.filter(review_record_id=review_id).order_by("id"))
    print("REVIEW", review_id, "count", len(feedbacks), [
        (f.decision, f.teacher_score, f.final_score, f.reviewer.get_username()) for f in feedbacks
    ])
for group in StudentGroup.objects.filter(name="下午联测组").order_by("school_name"):
    print("GROUP", group.pk, group.school_name, list(group.members.order_by("student_name").values_list("student_name", "user__username")))
for name in ("查涛", "郭诺晴"):
    print("PROFILE_SEARCH", name, list(Profile.objects.filter(student_name__contains=name).values_list("school_name", "student_name")))
    print("REVIEW_SEARCH", name, [
        (r.id, r.school_name, r.student_name, r.checked_at)
        for r in list_latest_records(settings.REVIEW_DATABASE_PATH)
        if name in r.student_name
    ])
