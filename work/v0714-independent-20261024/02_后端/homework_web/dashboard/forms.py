from django import forms
from django.db.models import Count

from accounts.models import Profile
from .models import Assignment, StudentGroup, TeacherFeedback


class _GroupChoiceField(forms.ModelMultipleChoiceField):
    """分组选项显示「名称 · 学校（人数）」。

    分组按 ``(学校, 名称)`` 唯一，同一批学生跨学校时会出现多条同名分组
    （「试运行产品经理组」在 3 所学校各一条）。只显示名称的话，教师在
    「发布给谁」里会看到几个一模一样的选项，没法判断选的是哪一条。
    """

    def label_from_instance(self, obj):
        count = getattr(obj, "member_count", None)
        if count is None:
            count = obj.members.count()
        return f"{obj.name} · {obj.school_name or '未填学校'}（{count} 人）"


class AssignmentForm(forms.ModelForm):
    class Meta:
        model = Assignment
        fields = (
            "title", "school_name", "audience", "task_version", "rubric_version",
            "target_groups", "target_students", "excluded_students",
            "instructions", "priority", "opens_at", "deadline_at", "status",
            "self_check_pass_score",
        )
        widgets = {
            "opens_at": forms.DateTimeInput(attrs={"type": "datetime-local"}),
            "deadline_at": forms.DateTimeInput(attrs={"type": "datetime-local"}),
            "instructions": forms.Textarea(attrs={"rows": 4}),
            "target_groups": forms.CheckboxSelectMultiple(),
            "target_students": forms.CheckboxSelectMultiple(),
            "excluded_students": forms.CheckboxSelectMultiple(),
            "self_check_pass_score": forms.NumberInput(attrs={"min": 0, "max": 100, "step": 1}),
        }

    def clean(self):
        cleaned = super().clean()
        opens_at = cleaned.get("opens_at")
        deadline_at = cleaned.get("deadline_at")
        if opens_at and deadline_at and deadline_at <= opens_at:
            self.add_error("deadline_at", "截止时间必须晚于开放时间。")
        return cleaned

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        # Older teacher clients/forms do not send this newly introduced field.
        self.fields["priority"].required = False
        self.fields["priority"].initial = Assignment.Priority.NORMAL
        self.fields["self_check_pass_score"].required = False
        self.fields["self_check_pass_score"].initial = 70
        self.fields["target_groups"] = _GroupChoiceField(
            queryset=StudentGroup.objects.filter(is_active=True)
            .annotate(member_count=Count("members"))
            .order_by("school_name", "name"),
            required=False,
            label="目标分组",
            widget=forms.CheckboxSelectMultiple(),
            help_text="不选表示发给该学校全体学生；可同时选择多个组。",
        )
        self.fields["target_students"].queryset = Profile.objects.filter(
            role=Profile.Role.STUDENT, user__is_active=True
        ).order_by("school_name", "student_name")
        self.fields["target_students"].help_text = "指定后只发给这些学生，不再向分组其他成员扩散。"
        self.fields["excluded_students"].queryset = Profile.objects.filter(
            role=Profile.Role.STUDENT, user__is_active=True
        ).order_by("school_name", "student_name")
        self.fields["excluded_students"].help_text = "优先级最高：写在这里的学生一定收不到。"
        self.fields["self_check_pass_score"].help_text = "达到此分数即可提交，不要求与标准答案完全一致；建议 60–80 分。"

    def clean_priority(self):
        return self.cleaned_data.get("priority") or Assignment.Priority.NORMAL

    def clean_self_check_pass_score(self):
        value = self.cleaned_data.get("self_check_pass_score")
        if value is None:
            return 70
        if not 0 <= value <= 100:
            raise forms.ValidationError("自查通过分数必须在 0 到 100 之间。")
        return value


class TeacherFeedbackForm(forms.ModelForm):
    class Meta:
        model = TeacherFeedback
        fields = ("decision", "teacher_score", "ai_weight_percent", "comment")
        widgets = {"comment": forms.Textarea(attrs={"rows": 4, "maxlength": 2000})}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["teacher_score"].label = "教师评分（0–100）"
        self.fields["ai_weight_percent"].label = "AI 初评占最终成绩比例（%）"
        self.fields["ai_weight_percent"].help_text = "设为 0% 时，最终成绩完全采用教师评分。"
        # Keep old teacher clients/forms compatible. Omitted weight means the
        # platform default (AI 40% + teacher 60%), rather than an invalid form.
        self.fields["ai_weight_percent"].required = False
        self.fields["ai_weight_percent"].initial = 40

    def clean(self):
        cleaned = super().clean()
        if cleaned.get("decision") == TeacherFeedback.Decision.RETURNED and not str(cleaned.get("comment") or "").strip():
            self.add_error("comment", "退回修改时必须填写具体原因。")
        score = cleaned.get("teacher_score")
        if score is not None and not 0 <= score <= 100:
            self.add_error("teacher_score", "教师评分必须在0到100分之间。")
        weight = cleaned.get("ai_weight_percent")
        if weight is None:
            weight = cleaned["ai_weight_percent"] = 40
        if weight is not None and not 0 <= weight <= 100:
            self.add_error("ai_weight_percent", "AI成绩权重必须在0%到100%之间。")
        return cleaned
