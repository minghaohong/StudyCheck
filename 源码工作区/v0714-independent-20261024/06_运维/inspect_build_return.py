"""Inspect _build return structure."""
from dashboard.personal_lineage import _build
from django.test import RequestFactory

rf = RequestFactory()
req = rf.get("/dashboard/personal-lineage/")
req.user = type("U", (), {"is_authenticated": True, "is_staff": True,
                          "is_superuser": True, "username": "admin"})()
data = _build(req)
print("type:", type(data))
if isinstance(data, dict):
    for k, v in data.items():
        if isinstance(v, list):
            print(f"  {k}: list[{len(v)}]")
            if v:
                print(f"    first keys: {list(v[0].keys()) if isinstance(v[0], dict) else v[0]}")
        elif isinstance(v, dict):
            print(f"  {k}: dict[{len(v)}]")
        else:
            print(f"  {k}: {v}")
