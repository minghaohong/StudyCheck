from django import forms
from django.contrib.auth import get_user_model
from django.contrib.auth.forms import AuthenticationForm, UserCreationForm
from django.db import transaction

from .models import Profile


class PortalAuthenticationForm(AuthenticationForm):
    username = forms.CharField(
        label="账号",
        widget=forms.TextInput(
            attrs={"class": "form-control", "autocomplete": "username", "autofocus": True}
        ),
    )
    password = forms.CharField(
        label="密码",
        strip=False,
        widget=forms.PasswordInput(attrs={"class": "form-control", "autocomplete": "current-password"}),
    )


class StudentRegistrationForm(UserCreationForm):
    school_name = forms.CharField(
        label="学校",
        max_length=120,
        widget=forms.TextInput(attrs={"class": "form-control", "autocomplete": "organization"}),
    )
    student_name = forms.CharField(
        label="姓名",
        max_length=80,
        widget=forms.TextInput(attrs={"class": "form-control", "autocomplete": "name"}),
    )

    class Meta(UserCreationForm.Meta):
        model = get_user_model()
        fields = ("school_name", "student_name", "username", "password1", "password2")

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["username"].label = "登录账号"
        self.fields["password1"].label = "密码"
        self.fields["password2"].label = "确认密码"
        for field_name in ("username", "password1", "password2"):
            self.fields[field_name].help_text = None
            self.fields[field_name].widget.attrs["class"] = "form-control"
        self.fields["username"].help_text = "以后登录时使用"
        self.fields["username"].widget.attrs["autocomplete"] = "username"
        self.fields["password1"].widget.attrs["autocomplete"] = "new-password"
        self.fields["password2"].widget.attrs["autocomplete"] = "new-password"

    def clean_school_name(self):
        return self.cleaned_data["school_name"].strip()

    def clean_student_name(self):
        return self.cleaned_data["student_name"].strip()

    def clean(self):
        cleaned_data = super().clean()
        school_name = cleaned_data.get("school_name")
        student_name = cleaned_data.get("student_name")
        if school_name and student_name and Profile.objects.filter(
            school_name__iexact=school_name,
            student_name__iexact=student_name,
        ).exists():
            self.add_error("student_name", "该学校和姓名已被注册")
        return cleaned_data

    @transaction.atomic
    def save(self, commit=True):
        if not commit:
            raise ValueError("StudentRegistrationForm requires commit=True")
        user = super().save(commit=True)
        profile = user.profile
        profile.role = Profile.Role.STUDENT
        profile.school_name = self.cleaned_data["school_name"]
        profile.student_name = self.cleaned_data["student_name"]
        profile.save(update_fields=("role", "school_name", "student_name"))
        return user


class AccountManagementForm(forms.Form):
    username = forms.CharField(
        label="登录账号",
        max_length=150,
        widget=forms.TextInput(attrs={"class": "form-control", "autocomplete": "username"}),
    )
    role = forms.ChoiceField(
        label="身份",
        choices=[choice for choice in Profile.Role.choices if choice[0] != Profile.Role.ADMIN],
        widget=forms.Select(attrs={"class": "form-select"}),
    )
    school_name = forms.CharField(
        label="学校",
        max_length=120,
        required=False,
        widget=forms.TextInput(attrs={"class": "form-control", "autocomplete": "organization"}),
    )
    student_name = forms.CharField(
        label="姓名",
        max_length=80,
        required=False,
        widget=forms.TextInput(attrs={"class": "form-control", "autocomplete": "name"}),
    )
    is_active = forms.BooleanField(label="启用账号", required=False, initial=True)
    password1 = forms.CharField(
        label="密码",
        required=False,
        widget=forms.PasswordInput(attrs={"class": "form-control", "autocomplete": "new-password"}),
    )
    password2 = forms.CharField(
        label="确认密码",
        required=False,
        widget=forms.PasswordInput(attrs={"class": "form-control", "autocomplete": "new-password"}),
    )

    def __init__(self, *args, user_instance=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.user_instance = user_instance
        if user_instance is not None:
            profile = user_instance.profile
            self.initial.update(
                username=user_instance.username,
                role=profile.role if profile.role in {Profile.Role.STUDENT, Profile.Role.TEACHER, Profile.Role.READONLY_TEACHER} else Profile.Role.TEACHER,
                school_name=profile.school_name,
                student_name=profile.student_name,
                is_active=user_instance.is_active,
            )
            if user_instance.is_staff:
                for field_name in ("username", "role", "is_active"):
                    self.fields[field_name].disabled = True
                self.fields["password1"].help_text = "管理员账号请在系统后台修改密码。"

    def clean_username(self):
        username = self.cleaned_data["username"].strip()
        users = get_user_model().objects.filter(username__iexact=username)
        if self.user_instance is not None:
            users = users.exclude(pk=self.user_instance.pk)
        if users.exists():
            raise forms.ValidationError("这个登录账号已经存在")
        return username

    def clean(self):
        cleaned_data = super().clean()
        role = cleaned_data.get("role")
        school_name = (cleaned_data.get("school_name") or "").strip()
        student_name = (cleaned_data.get("student_name") or "").strip()
        password1 = cleaned_data.get("password1") or ""
        password2 = cleaned_data.get("password2") or ""

        if role == Profile.Role.STUDENT:
            if not school_name:
                self.add_error("school_name", "学生必须填写学校")
            if not student_name:
                self.add_error("student_name", "学生必须填写姓名")
            if school_name and student_name:
                profiles = Profile.objects.filter(
                    school_name__iexact=school_name,
                    student_name__iexact=student_name,
                )
                if self.user_instance is not None:
                    profiles = profiles.exclude(user=self.user_instance)
                if profiles.exists():
                    self.add_error("student_name", "该学校和姓名已被注册")

        if self.user_instance is None and not password1:
            self.add_error("password1", "新账号必须设置密码")
        if password1 != password2:
            self.add_error("password2", "两次输入的密码不一致")
        if password1 and len(password1) < 8:
            self.add_error("password1", "密码至少需要 8 位")

        cleaned_data["school_name"] = school_name if role == Profile.Role.STUDENT else ""
        cleaned_data["student_name"] = student_name if role == Profile.Role.STUDENT else ""
        return cleaned_data

    @transaction.atomic
    def save(self):
        data = self.cleaned_data
        user_model = get_user_model()
        user = self.user_instance or user_model()
        if not user.is_staff:
            user.username = data["username"]
            user.is_active = data.get("is_active", False)
        if data.get("password1"):
            user.set_password(data["password1"])
        user.save()
        profile, _ = Profile.objects.get_or_create(user=user)
        if not user.is_staff:
            profile.role = data["role"]
            profile.school_name = data["school_name"]
            profile.student_name = data["student_name"]
            profile.save()
        return user
