import json

from django.contrib.auth import get_user_model
from django.test import Client


teacher = get_user_model().objects.get(username="codex_e2e_teacher")
client = Client(HTTP_HOST="xn--0trse316ksta.top")
client.force_login(teacher)
response = client.get("/teacher/assignments/")
text = response.content.decode("utf-8")
checks = {
    "http_status": response.status_code,
    "has_group_panel": "学习小组" in text,
    "has_group_name": "v0.5.0联测组" in text,
    "has_publish_form": "创建作业" in text,
    "has_markdown_upload": "上传作业 Markdown" in text,
    "has_assignment": "v0.5.0前后端联测作业" in text,
}
assert response.status_code == 200 and all(value for key, value in checks.items() if key != "http_status"), checks
print(json.dumps(checks, ensure_ascii=False))
