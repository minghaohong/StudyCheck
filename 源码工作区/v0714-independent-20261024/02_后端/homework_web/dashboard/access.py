from functools import wraps

from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied

from accounts.models import Profile, role_for_user


def roles_required(*allowed_roles):
    """角色门禁（SC-01b 只读教师补充）。

    只读教师在安全方法（GET/HEAD/OPTIONS）上等同教师，可看教师页；
    写方法上装饰器放行、由 ReadOnlyTeacherMiddleware 拦截（纵深防御）。
    """

    def decorator(view_func):
        @login_required
        @wraps(view_func)
        def wrapped(request, *args, **kwargs):
            role = role_for_user(request.user)
            if role not in allowed_roles:
                if (
                    role == Profile.Role.READONLY_TEACHER
                    and request.method in ("GET", "HEAD", "OPTIONS")
                    and Profile.Role.TEACHER in allowed_roles
                ):
                    return view_func(request, *args, **kwargs)
                raise PermissionDenied
            return view_func(request, *args, **kwargs)

        return wrapped

    return decorator
