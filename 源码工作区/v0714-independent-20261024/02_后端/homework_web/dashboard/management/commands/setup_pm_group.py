"""建立「试运行产品经理组」。

为什么是一所学校一个组
----------------------
``StudentGroup`` 的唯一定义是 ``(学校, 分组名称)``，成员是 ``accounts.Profile``。
同一批学生分布在四所学校时，只能按学校拆成若干条同名分组——这和线上已有的
「下午联测组」（5 所学校 5 条）是同一套做法。

名单来源是教师给的 13 人，与 V11 看板名单一致。

幂等：重复执行只补成员，不会重复建组；带 ``--dry-run`` 只打印计划。
"""

from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand
from django.db import transaction

from accounts.models import Profile
from dashboard.models import StudentGroup

GROUP_NAME = "试运行产品经理组"
DESCRIPTION = "2026 秋试运行班 · V11 第1周自由安排"

# 名单以教师提供的截图为准；顺序无关，学校按账号库现有写法。
ROSTER = [
    ("梁培杰", "广州新华学院"),
    ("龙静怡", "广州新华学院"),
    ("许炜昊", "广州新华学院"),
    ("郭良玺", "广州新华学院"),
    ("吕雨书", "广州新华学院"),
    ("吴奕枫", "广州新华学院"),
    ("李宇航", "广州新华学院"),
    ("李洁梅", "广州工商学院"),
    ("张智文", "广州工商学院"),
    ("萧诗琪", "广州工商学院"),
    ("梁文铨", "广州工商学院"),
    ("樊浩轩", "广州理工学院"),
    ("廖晓熙", "广州理工学院"),
]

# 没有账号的人用这个名字建占位账号：拼音统一按账号库现有前缀规则。
USERNAME_HINTS = {
    ("梁培杰", "广州新华学院"): "xinhua_liangpeijie",
    ("许炜昊", "广州新华学院"): "xinhua_xuweihao",
}


class Command(BaseCommand):
    help = "建立「试运行产品经理组」（按学校拆分，幂等）"

    def add_arguments(self, parser):
        parser.add_argument("--dry-run", action="store_true", help="只打印计划，不写库")
        parser.add_argument(
            "--operator", default="洪铭浩", help="记为创建人的管理员账号名（默认洪铭浩）"
        )

    def handle(self, *args, **options):
        dry = options["dry_run"]
        User = get_user_model()
        operator = User.objects.filter(username=options["operator"], is_active=True).first()
        if operator is None:
            operator = User.objects.filter(is_staff=True, is_active=True).order_by("id").first()
        if operator is None:
            self.stderr.write("找不到可用的管理员账号，已中止。")
            return

        self.stdout.write(f"创建人：{operator.username}")
        created_accounts, missing, groups = [], [], {}

        with transaction.atomic():
            profiles = {}
            for name, school in ROSTER:
                profile = Profile.objects.filter(student_name=name, school_name=school).first()
                if profile is None:
                    # 同校同名的人可能写在不同的学校写法下，退一步按姓名找
                    profile = Profile.objects.filter(student_name=name).first()
                if profile is None:
                    username = USERNAME_HINTS.get((name, school)) or f"student_{abs(hash((name, school))) % 10**8}"
                    missing.append((name, school, username))
                    if dry:
                        continue
                    user = User.objects.create(username=username, is_active=True)
                    user.set_unusable_password()
                    user.save(update_fields=["password"])
                    # accounts/signals.py 在 post_save 时已经建过 Profile，这里只补字段
                    profile, _ = Profile.objects.get_or_create(user=user)
                    profile.role = Profile.Role.STUDENT
                    profile.school_name = school
                    profile.student_name = name
                    profile.save()
                    created_accounts.append(f"{name}（{school}）→ {username}")
                profiles[(name, school)] = profile

            if dry:
                for name, school, username in missing:
                    self.stdout.write(f"  将建占位账号：{name} / {school} / {username}")

            for name, school in ROSTER:
                profile = profiles.get((name, school))
                if profile is None:
                    continue
                group, created = StudentGroup.objects.get_or_create(
                    name=GROUP_NAME, school_name=school,
                    defaults={"description": DESCRIPTION, "created_by": operator, "is_active": True},
                )
                if not dry:
                    group.members.add(profile)
                groups.setdefault(school, []).append(name)
                if created:
                    self.stdout.write(f"  新建分组：{school} · {GROUP_NAME}")

            if dry:
                transaction.set_rollback(True)

        self.stdout.write("")
        for school in sorted(groups):
            names = groups[school]
            self.stdout.write(f"{school}：{len(names)} 人 —— {'、'.join(names)}")
        total = sum(len(v) for v in groups.values())
        self.stdout.write(f"合计 {total} 人 / {len(groups)} 个分组（同名的按学校拆）")
        if created_accounts:
            self.stdout.write("新建占位账号（未设密码，需学生自行找回或由管理员设置）：")
            for line in created_accounts:
                self.stdout.write(f"  - {line}")
        if dry:
            self.stdout.write("（dry-run，未写入任何数据）")
