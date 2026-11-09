"""Teacher-page check: verify per-person counts after manifest redeploy."""
from dashboard.personal_lineage import _build
from django.test import RequestFactory

rf = RequestFactory()
req = rf.get("/dashboard/personal-lineage/")
req.user = type("U", (), {"is_authenticated": True, "is_staff": True,
                          "is_superuser": True, "username": "admin"})()
data = _build(req)
rows = data.get("students", data.get("rows", []))
print("rows:", len(rows))
issues = []
tt = tb = tr = trem = 0
for r in rows:
    t = r.get("target_video_count", 0)
    b = r.get("student_report_or_cloud_baseline_count", 0)
    rec = r.get("recognized_unique_count", 0)
    rem = r.get("remaining_video_count", 0)
    tt += t; tb += b; tr += rec; trem += rem
    if rec > t:
        issues.append(f"{r.get('student_id','?')} recog {rec}>{t}")
    if b > t:
        issues.append(f"{r.get('student_id','?')} base {b}>{t}")
    if t - rec != rem:
        issues.append(f"{r.get('student_id','?')} rem {rem} != {t}-{rec}")
print(f"target={tt} baseline={tb} recognized={tr} remaining={trem}")
print(f"issues={len(issues)}")
for i in issues[:10]:
    print(" ", i)
print("TEACHER_PAGE_OK" if not issues else "TEACHER_PAGE_ISSUES")
