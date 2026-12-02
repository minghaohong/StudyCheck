import json
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from accounts.models import Profile


shared_code = "12345678"
profiles = list(
    Profile.objects.filter(role=Profile.Role.STUDENT, user__is_active=True, user__is_staff=False)
    .exclude(student_name="")
    .exclude(school_name="")
    .select_related("user")
    .order_by("school_name", "student_name")
)

passed = []
failed = []
for profile in profiles:
    query = urlencode(
        {
            "student_name": profile.student_name,
            "school_name": profile.school_name,
            "recovery_code": shared_code,
        }
    )
    request = Request(
        f"http://127.0.0.1:18790/api/student-profile?{query}",
        headers={"Authorization": "Bearer studycheck-public-v086"},
    )
    try:
        with urlopen(request, timeout=10) as response:
            payload = json.loads(response.read().decode("utf-8"))
        if response.status == 200 and payload.get("ok") is True and payload.get("created") is False:
            passed.append((profile.school_name, profile.student_name))
        else:
            failed.append((profile.school_name, profile.student_name, response.status, payload))
    except HTTPError as exc:
        failed.append((profile.school_name, profile.student_name, exc.code, exc.read().decode("utf-8")))
    except Exception as exc:
        failed.append((profile.school_name, profile.student_name, type(exc).__name__, str(exc)))

print(f"tested={len(profiles)}")
print(f"passed={len(passed)}")
print(f"failed={len(failed)}")
if failed:
    for item in failed:
        print("FAIL", item)
    raise SystemExit(1)
