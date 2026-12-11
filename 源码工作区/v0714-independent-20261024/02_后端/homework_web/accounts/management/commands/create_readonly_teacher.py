# -*- coding: utf-8 -*-
"""建只读教师账号（演示临时账号，用完停用），SC-01b / Q14 第 5 点。

用法：
    manage.py create_readonly_teacher --username prof_readonly
    manage.py create_readonly_teacher --username prof_readonly --password '临时的强密码'
    manage.py create_readonly_teacher --username prof_readonly --deactivate

不给 --password 时生成 16 位随机强密码，只在 stdout 打印一次，
调用方负责当面转交给本人，不进文件、不进日志。
"""
import secrets
import string

from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand, CommandError

from accounts.models import Profile


class Command(BaseCommand):
    help = "创建只读教师账号（或把已有账号转为只读教师）；--deactivate 停用。"

    def add_arguments(self, parser):
        parser.add_argument("--username", required=True, help="登录账号")
        parser.add_argument(
            "--password",
            default="",
            help="密码；不给则生成 16 位随机强密码并只打印一次",
        )
        parser.add_argument("--deactivate", action="store_true", help="停用该只读账号（用完停用）")
        parser.add_argument("--reactivate", action="store_true", help="重新启用该只读账号")

    def handle(self, *args, **options):
        username = (options["username"] or "").strip()
        if not username:
            raise CommandError("username 不能为空")
        user_model = get_user_model()
        user = user_model.objects.filter(username__iexact=username).first()
        if options["deactivate"]:
            if user is None:
                raise CommandError(f"账号不存在：{username}")
            user.is_active = False
            user.save(update_fields=["is_active"])
            self.stdout.write(f"已停用只读账号：{user.username}")
            return
        password = options["password"] or "".join(
            secrets.choice(string.ascii_letters + string.digits) for _ in range(16)
        )
        generated = not options["password"]
        if user is None:
            user = user_model(username=username)
            user.set_password(password)
            user.is_active = True
            user.save()
            created = True
        else:
            if user.is_staff or user.is_superuser:
                raise CommandError("管理员账号不能转为只读教师")
            user.set_password(password)
            user.is_active = True
            user.save()
            created = False
        profile, _ = Profile.objects.get_or_create(user=user)
        profile.role = Profile.Role.READONLY_TEACHER
        profile.save(update_fields=["role"])
        if options.get("reactivate"):
            user.is_active = True
            user.save(update_fields=["is_active"])
        self.stdout.write(f"{'已创建' if created else '已转为'}只读教师账号：{user.username}")
        if generated:
            self.stdout.write(f"密码（只显示一次，请立即转交给本人）：{password}")
