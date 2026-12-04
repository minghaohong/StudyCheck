"""个人截止时间的解析、审计及教师配置入口。"""
from django import forms
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.shortcuts import get_object_or_404, redirect, render
from django.contrib import messages
from django.views.decorators.http import require_http_methods
from accounts.models import Profile, role_for_user
from . import audience
from .access import roles_required
from .models import Assignment, StudentDeadline, StudentDeadlineChange


def override_for(kind, target_key, school_name, student_name):
    return StudentDeadline.objects.filter(
        kind=kind, target_key=target_key, school_name=school_name.strip(),
        student_name=student_name.strip(),
    ).first()


def effective_deadline(assignment, school_name="", student_name=""):
    item = override_for("assignment", assignment.assignment_id, school_name, student_name) if student_name else None
    return item.deadline_at if item else assignment.deadline_at


def public_policy(assignment, school_name="", student_name=""):
    value = effective_deadline(assignment, school_name, student_name)
    return {
        "deadline_at": value.isoformat() if value else None,
        "default_deadline_at": assignment.deadline_at.isoformat() if assignment.deadline_at else None,
        "deadline_source": "personal" if student_name and override_for(
            "assignment", assignment.assignment_id, school_name, student_name
        ) else "assignment",
    }


def save_override(*, kind, target_key, school_name, student_name, deadline, reason, user):
    keys = dict(kind=kind, target_key=target_key, school_name=school_name.strip(), student_name=student_name.strip())
    with transaction.atomic():
        old = StudentDeadline.objects.select_for_update().filter(**keys).first()
        before = old.deadline_at if old else None
        if deadline is None:
            StudentDeadline.objects.filter(**keys).delete()
        else:
            StudentDeadline.objects.update_or_create(
                **keys, defaults={"deadline_at": deadline, "reason": reason, "updated_by": user}
            )
        StudentDeadlineChange.objects.create(
            **keys, old_deadline_at=before, new_deadline_at=deadline, reason=reason, operator=user
        )


class DeadlineForm(forms.Form):
    student = forms.ModelChoiceField(label="学生", queryset=Profile.objects.none())
    deadline_at = forms.DateTimeField(
        label="个人截止时间", required=False,
        widget=forms.DateTimeInput(attrs={"type": "datetime-local"}, format="%Y-%m-%dT%H:%M"),
    )
    reason = forms.CharField(label="修改原因", required=False, max_length=240)
    confirm_earlier = forms.BooleanField(label="确认将该学生的截止时间提前", required=False)


@require_http_methods(["GET", "POST"])
@roles_required(Profile.Role.TEACHER, Profile.Role.ADMIN)
def assignment_deadlines(request, assignment_id):
    assignment = get_object_or_404(Assignment, pk=assignment_id)
    if role_for_user(request.user) != Profile.Role.ADMIN and assignment.created_by_id != request.user.pk:
        raise PermissionDenied("只能调整自己管理的作业。")
    students = audience.resolve_for_assignment(assignment)["students"]
    form = DeadlineForm(request.POST or None)
    form.fields["student"].queryset = Profile.objects.filter(pk__in=[x.pk for x in students])
    if request.method == "POST" and form.is_valid():
        student = form.cleaned_data["student"]
        value = form.cleaned_data["deadline_at"]
        resetting = request.POST.get("action") == "reset"
        if resetting:
            value = None
        before = effective_deadline(assignment, student.school_name, student.student_name)
        if value is None and not resetting:
            form.add_error("deadline_at", "请选择时间；恢复统一时间请点击专用按钮。")
        elif value and assignment.opens_at and value < assignment.opens_at:
            form.add_error("deadline_at", "截止时间不能早于作业开放时间。")
        elif value and (before is None or value < before) and not form.cleaned_data["confirm_earlier"]:
            form.add_error("confirm_earlier", "本次会提前或新增提交限制，请勾选确认。")
        else:
            # 同一作业的教师修改串行化，包括首次创建覆盖记录。
            with transaction.atomic():
                Assignment.objects.select_for_update().get(pk=assignment.pk)
                save_override(kind="assignment", target_key=assignment.assignment_id,
                              school_name=student.school_name, student_name=student.student_name,
                              deadline=value, reason=form.cleaned_data["reason"], user=request.user)
            messages.success(request, f"已更新 {student.student_name} 的截止时间。")
            return redirect("teacher-assignment-deadlines", assignment_id=assignment.pk)
    items = StudentDeadline.objects.filter(kind="assignment", target_key=assignment.assignment_id)
    history = StudentDeadlineChange.objects.filter(kind="assignment", target_key=assignment.assignment_id).select_related("operator")[:30]
    return render(request, "dashboard/assignment_deadlines.html", {
        "assignment": assignment, "form": form, "items": items, "history": history,
    })
