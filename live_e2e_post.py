import json
import os
import urllib.request


with open("/tmp/live_e2e_payload.json", "rb") as payload_file:
    body = payload_file.read()
request = urllib.request.Request(
    "http://127.0.0.1:18790/api/review-results",
    data=body,
    method="POST",
    headers={
        "Authorization": "Bearer " + os.environ["RECEIVER_API_TOKEN"],
        "Content-Type": "application/json",
    },
)
with urllib.request.urlopen(request, timeout=15) as response:
    result = json.loads(response.read().decode("utf-8"))
    print(json.dumps({
        "http_status": response.status,
        "success": result.get("success"),
        "accepted_count": result.get("accepted_count"),
        "duplicate_count": result.get("duplicate_count"),
        "receipts": result.get("receipts"),
    }, ensure_ascii=False))
