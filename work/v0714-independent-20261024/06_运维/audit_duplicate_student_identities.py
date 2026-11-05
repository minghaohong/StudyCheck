from accounts.models import Profile

names = ["冯思语", "廖一涵", "黄恩琪"]
rows = Profile.objects.filter(student_name__in=names).values_list(
    "user__username",
    "student_name",
    "school_name",
    "role",
    "user__is_active",
    "user__is_staff",
    "user__is_superuser",
)
for row in rows:
    print(row)

print("USERNAME_ROWS")
for row in Profile.objects.filter(user__username__in=names).values_list(
    "user__username",
    "student_name",
    "school_name",
    "role",
    "user__is_active",
    "user__is_staff",
    "user__is_superuser",
):
    print(row)
