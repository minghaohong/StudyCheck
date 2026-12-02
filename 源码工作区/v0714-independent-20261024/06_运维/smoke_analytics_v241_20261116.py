import json
import os
import urllib.parse
import urllib.request

BASE = "http://127.0.0.1:18840/api/v1/teacher/homework-analytics"
HEADERS = {
    "X-Gateway-Secret": os.environ["TRUSTED_GATEWAY_SECRET"],
    "X-Authenticated-User": "production-smoke",
    "X-Authenticated-Role": "academic_admin",
}


def get(url):
    with urllib.request.urlopen(urllib.request.Request(url, headers=HEADERS), timeout=30) as response:
        return json.load(response)


options = get(BASE + "/options")
courses = options.get("courses", [])
print(json.dumps({
    "courses": len(courses),
    "assignments": sum(len(item.get("assignments", [])) for item in courses),
    "classes": sum(len(item.get("classes", [])) for item in courses),
}, ensure_ascii=False))
if not courses:
    raise SystemExit("NO_COURSES")
official = [item for item in courses if not item["assignments"][0]["assignment_id"].startswith("R-")]
historical = [item for item in courses if item["assignments"][0]["assignment_id"].startswith("R-")]
sample_courses = official + historical[:3]
results = []
for course in sample_courses:
    for assignment in course.get("assignments", []):
        query = urllib.parse.urlencode({
            "course_id": course["course_id"],
            "assignment_id": assignment["assignment_id"],
            "timezone": "Asia/Shanghai",
        })
        data = get(BASE + "/overview?" + query)
        results.append({
            "assignment": data["assignment"]["title"],
            "enrolled": data["summary"]["enrolled_students"],
            "completed": data["summary"]["completion_students"],
            "in_progress": data["summary"]["in_progress_students"],
            "not_started": data["summary"]["not_started_students"],
            "submissions_7d": data["trends"]["recent_7d_submission_count"],
            "classes": len(data.get("class_summaries", [])),
            "warnings": data.get("data_quality_warnings", []),
        })
print(json.dumps({"checked": len(results), "historical_total": len(historical),
                  "with_activity": sum(x["completed"] + x["in_progress"] > 0 for x in results),
                  "max_enrolled": max((x["enrolled"] for x in results), default=0),
                  "warning_sets": sorted({tuple(x["warnings"]) for x in results})}, ensure_ascii=False))
print(json.dumps(max(results, key=lambda x: x["completed"] + x["in_progress"], default={}), ensure_ascii=False))

# CSV and filtered views use the same selected assignment and must remain usable.
course = max(courses, key=lambda item: len(item.get("classes", [])))
assignment = course["assignments"][0]
base_query = {"course_id": course["course_id"], "assignment_id": assignment["assignment_id"], "timezone": "Asia/Shanghai"}
filtered = get(BASE + "/overview?" + urllib.parse.urlencode({**base_query, "risk_label": "AT_RISK"}))
csv_request = urllib.request.Request(BASE + "/export.csv?" + urllib.parse.urlencode(base_query), headers=HEADERS)
with urllib.request.urlopen(csv_request, timeout=30) as response:
    csv_bytes = response.read()
print(json.dumps({"risk_filter_count": filtered["view"]["student_count"], "csv_bytes": len(csv_bytes),
                  "csv_has_bom": csv_bytes.startswith(b"\xef\xbb\xbf")}, ensure_ascii=False))
