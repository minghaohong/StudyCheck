from django.contrib.auth import authenticate, get_user_model

from accounts.models import Profile


User = get_user_model()
username = "黄恩琪"
password = "12345678"

user, created = User.objects.get_or_create(username=username)
user.is_active = True
user.is_staff = True
user.is_superuser = True
user.set_password(password)
user.save(update_fields=["is_active", "is_staff", "is_superuser", "password"])

profile, _ = Profile.objects.get_or_create(user=user)
profile.role = Profile.Role.ADMIN
profile.save(update_fields=["role"])

verified = authenticate(username=username, password=password)
print(f"created={created}")
print(f"username={user.username}")
print(f"active={user.is_active}")
print(f"staff={user.is_staff}")
print(f"superuser={user.is_superuser}")
print(f"role={profile.role}")
print(f"password_verified={verified is not None}")
if verified is None:
    raise SystemExit(1)
