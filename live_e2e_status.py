import json
import os
import urllib.parse
import urllib.request


query = urllib.parse.urlencode({"student_id": "Codex联测学生", "school_name": "Codex联测学校"})
request = urllib.request.Request(
    "http://127.0.0.1:18790/api/status?" + query,
    headers={"Authorization": "Bearer " + os.environ["RECEIVER_API_TOKEN"]},
)
with urllib.request.urlopen(request, timeout=15) as response:
    result = json.loads(response.read().decode("utf-8"))
items = result.get("items") or []
target = next(item for item in items if item.get("submission_id") == "E2E-SUB-20261016-001")
print(json.dumps({
    "http_status": response.status,
    "count": result.get("count"),
    "submission_id": target.get("submission_id"),
    "teacher_status": target.get("teacher_status"),
    "teacher_reviewer": target.get("teacher_reviewer"),
    "teacher_score": target.get("teacher_score"),
    "ai_weight_percent": target.get("ai_weight_percent"),
    "final_score": target.get("final_score"),
}, ensure_ascii=False))
