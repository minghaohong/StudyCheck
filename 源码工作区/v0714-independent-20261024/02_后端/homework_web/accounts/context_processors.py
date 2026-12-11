# -*- coding: utf-8 -*-
"""模板上下文：只读教师标识（SC-01b），供模板隐藏写按钮与显示横幅。"""
from .models import is_readonly_teacher


def readonly_flag(request):
    user = getattr(request, "user", None)
    if user is None or not getattr(user, "is_authenticated", False):
        return {"is_readonly_teacher": False}
    return {"is_readonly_teacher": is_readonly_teacher(user)}
