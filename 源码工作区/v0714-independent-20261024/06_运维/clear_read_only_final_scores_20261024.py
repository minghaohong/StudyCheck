"""Correct only the ten 2026-10-24 read-only notes to carry no final grade."""

from django.db import transaction
from dashboard.models import TeacherFeedback

ids = [74, 76, 78, 79, 87, 89, 92, 94, 95, 96]
with transaction.atomic():
    for review_id in ids:
        row = TeacherFeedback.objects.select_for_update().get(review_record_id=review_id)
        if (
            row.decision != TeacherFeedback.Decision.NOTE
            or row.teacher_score is not None
            or row.comment != "已阅：核对本次云端自查记录；未调整教师评分。"
            or row.final_score != 100.0
        ):
            raise RuntimeError(f"Unexpected feedback state for review {review_id}; rolled back")
        row.final_score = None
        row.save(update_fields=["final_score"])
        print("READ_ONLY_NO_GRADE", review_id, row.student_name)
