from django.contrib.auth import get_user_model
from django.contrib.auth.signals import user_logged_in, user_login_failed
from django.db.models.signals import post_save
from django.dispatch import receiver

from .models import Profile


@receiver(post_save, sender=get_user_model())
def ensure_profile(sender, instance, created, **kwargs):
    if created:
        Profile.objects.create(user=instance)


@receiver(user_login_failed)
def record_login_failure(sender, credentials, request, **kwargs):
    """登录失败记一条；已锁定时不再记，锁定期不因继续输错而延长。"""
    from .login_lockout import get_client_ip, is_locked, record_failure

    username = ((credentials or {}).get("username") or "").strip()
    if not username:
        return
    ip_address = get_client_ip(request)
    if is_locked(username, ip_address):
        return
    record_failure(username, ip_address)


@receiver(user_logged_in)
def clear_login_failures(sender, request, user, **kwargs):
    """成功登录清掉该账号在该 IP 上的失败记录。"""
    from .login_lockout import clear_failures, get_client_ip

    clear_failures(user.get_username(), get_client_ip(request))
