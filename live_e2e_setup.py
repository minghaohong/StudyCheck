from django.contrib.auth import get_user_model

from accounts.models import Profile
from dashboard.models import Assignment, AssignmentVersion, StudentGroup


User = get_user_model()
teacher, _ = User.objects.get_or_create(username="codex_e2e_teacher")
teacher_profile, _ = Profile.objects.get_or_create(
    user=teacher,
    defaults={"role": "admin", "school_name": "Codex联测学校", "student_name": "联测教师"},
)
teacher_profile.role = "admin"
teacher_profile.school_name = "Codex联测学校"
teacher_profile.student_name = "联测教师"
teacher_profile.save()

student, _ = User.objects.get_or_create(username="codex_e2e_student")
student_profile, _ = Profile.objects.get_or_create(
    user=student,
    defaults={"role": "student", "school_name": "Codex联测学校", "student_name": "Codex联测学生"},
)
student_profile.role = "student"
student_profile.school_name = "Codex联测学校"
student_profile.student_name = "Codex联测学生"
student_profile.save()

outsider, _ = User.objects.get_or_create(username="codex_e2e_outsider")
outsider_profile, _ = Profile.objects.get_or_create(
    user=outsider,
    defaults={"role": "student", "school_name": "Codex联测学校", "student_name": "Codex未入组学生"},
)
outsider_profile.role = "student"
outsider_profile.school_name = "Codex联测学校"
outsider_profile.student_name = "Codex未入组学生"
outsider_profile.save()

group, _ = StudentGroup.objects.get_or_create(
    name="v0.5.0联测组",
    school_name="Codex联测学校",
    defaults={"description": "仅用于正式上线联测", "created_by": teacher},
)
group.members.add(student_profile)

assignment, _ = Assignment.objects.update_or_create(
    assignment_id="E2E-20261016-001",
    defaults={
        "title": "v0.5.0前后端联测作业",
        "school_name": "Codex联测学校",
        "audience": "",
        "task_version": 1,
        "rubric_version": "e2e-v1",
        "instructions": "仅用于2026-10-16联合测试",
        "status": "published",
        "priority": 80,
        "created_by": teacher,
        "required_videos": [],
        "min_learning_seconds": 0,
        "fields_schema": {"answer": {"type": "text", "required": True}},
        "rubric": {"max_score": 100},
        "source_markdown": "# 联测作业",
    },
)
AssignmentVersion.objects.update_or_create(
    assignment=assignment,
    task_version=1,
    defaults={
        "rubric_version": "e2e-v1",
        "snapshot": {
            "assignment_id": assignment.assignment_id,
            "title": assignment.title,
            "school_name": assignment.school_name,
            "task_version": 1,
            "rubric_version": "e2e-v1",
            "instructions": assignment.instructions,
            "required_videos": [],
            "min_learning_seconds": 0,
            "fields_schema": assignment.fields_schema,
            "rubric": assignment.rubric,
            "source_markdown": assignment.source_markdown,
            "status": "published",
            "priority": 80,
        },
        "created_by": teacher,
    },
)
assignment.target_groups.set([group])
print(assignment.assignment_id)
