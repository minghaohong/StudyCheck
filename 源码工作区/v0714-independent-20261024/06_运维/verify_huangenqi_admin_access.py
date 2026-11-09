from django.test import Client


client = Client()
logged_in = client.login(username="黄恩琪", password="12345678")
response = client.get("/teacher/", HTTP_HOST="xn--0trse316ksta.top")
print(f"login={logged_in}")
print(f"teacher_status={response.status_code}")
print(f"teacher_location={response.headers.get('Location', '')}")
if not logged_in or response.status_code not in (200, 302):
    raise SystemExit(1)
