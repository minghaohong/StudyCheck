from django.test import Client


client = Client(HTTP_HOST="xn--0trse316ksta.top")
assert client.login(username="黄恩琪", password="12345678")

paths = [
    "/teacher/",
    "/teacher/submissions/",
    "/teacher/completion/",
]
needles = ["梁培杰", "needs_manual_review", "teacher-auto-refresh", "15 秒后刷新"]
for path in paths:
    response = client.get(path)
    body = response.content.decode("utf-8", errors="replace")
    print("PATH", path, "STATUS", response.status_code, "BYTES", len(response.content))
    for needle in needles:
        print("CONTAINS", repr(needle), needle in body)
