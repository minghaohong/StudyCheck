"""One isolated live server check of teacher assignment -> plan -> student APIs.

Uses only the existing 1030 test group. Newly created test records are closed
after assertions, including when a later assertion fails.
"""
from __future__ import annotations

import http.cookiejar
import json
import os
import sys
import time
import urllib.parse
import urllib.request

sys.path.insert(0, "/srv/studycheck/current/cloud_services/homework_web")
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "homework_web.settings")
import django
django.setup()

from django.conf import settings
from accounts.models import Profile
from dashboard import plan_store
from dashboard.models import Assignment

BASE = "http://127.0.0.1:18800"
RECEIVER = "http://127.0.0.1:18790"
SCHOOL = "1030测试组"
NAME = "1"
OTHER = "2"
RECOVERY = "12345678"
TOKEN = os.environ["STUDYCHECK_TEST_PUBLIC_TOKEN"]
TEACHER_PASSWORD = os.environ["STUDYCHECK_TEST_TEACHER_PASSWORD"]
title = "【v0.9.15联调】排期闭环-" + str(int(time.time()))
jar = http.cookiejar.CookieJar()
opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(jar))
assignment = None
batch_id = ""
checks = []


def check(label, condition):
    checks.append((label, bool(condition)))
    if not condition:
        raise AssertionError(label)


def get(path):
    with opener.open(BASE + path, timeout=15) as response:
        return response.status, response.read().decode("utf-8", "replace")


def form_post(path, fields):
    csrf = next((item.value for item in jar if item.name == "csrftoken"), "")
    assert csrf, "CSRF cookie missing"
    body = urllib.parse.urlencode({**fields, "csrfmiddlewaretoken": csrf}, doseq=True).encode()
    request = urllib.request.Request(BASE + path, data=body, method="POST", headers={
        "Content-Type": "application/x-www-form-urlencoded",
        "Referer": BASE + path,
    })
    with opener.open(request, timeout=20) as response:
        return response.status, response.geturl(), response.read().decode("utf-8", "replace")


def student_plan(name):
    body = json.dumps({"action": "fetch", "student_name": name,
                       "school_name": SCHOOL, "recovery_code": RECOVERY}).encode()
    request = urllib.request.Request(RECEIVER + "/api/study-plan", data=body, method="POST", headers={
        "Content-Type": "application/json", "Authorization": "Bearer " + TOKEN,
    })
    with urllib.request.urlopen(request, timeout=20) as response:
        return response.status, json.load(response)


try:
    status, _ = get("/login/")
    check("login page", status == 200)
    status, url, _ = form_post("/login/", {"username": "t1030_linkage", "password": TEACHER_PASSWORD})
    print("LOGIN_RESULT", status, url)
    check("teacher login", status == 200 and "/teacher/" in url)

    profile = Profile.objects.get(school_name=SCHOOL, student_name=NAME, role=Profile.Role.STUDENT)
    status, _, _ = form_post("/teacher/wizard/", {
        "title": title, "school_name": SCHOOL, "status": "published",
        "priority": "50", "task_version": "1", "self_check_pass_score": "70",
        "min_learning_seconds": "0", "answer_minutes": "20",
        "instructions": "联调专用测试作业，结束后关闭。",
        "source_markdown": "# 联调测试\n\n请完成 1+2。\n",
        "student_ids": [str(profile.pk)],
    })
    assignment = Assignment.objects.filter(title=title).first()
    check("teacher wizard published assignment", status == 200 and assignment is not None
          and assignment.status == Assignment.Status.PUBLISHED)
    check("assignment targets student 1 only", assignment.target_students.filter(pk=profile.pk).exists()
          and assignment.target_students.count() == 1)

    status, html = get(f"/teacher/wizard/?assignment={assignment.pk}")
    check("wizard exposes linked planning", status == 200 and "按这份作业的学生课表排期" in html)
    status, html = get(f"/teacher/plan/?assignment={assignment.pk}")
    check("plan page preselects matching student", status == 200
          and f'value="{SCHOOL}||{NAME}" checked' in html)
    check("plan page excludes other student", f'value="{SCHOOL}||{OTHER}" checked' not in html)

    form = {
        "assignment": str(assignment.pk), "scope_student": [f"{SCHOOL}||{NAME}"],
        "scope_school": SCHOOL, "tasks_text": f"{title} | 20 |",
        "plan_title": title, "start_date": "2026-11-02", "days": "7",
        "week": "1", "daily_max_minutes": "90", "max_chunk": "60",
        "split": "1", "engine": "rule",
    }
    status, _, html = form_post("/teacher/plan/", form)
    check("teacher sees individual plan preview", status == 200 and NAME in html
          and title in html and "已排" in html)
    status, _, _ = form_post("/teacher/plan/", {**form, "action": "save"})
    batch = next((item for item in plan_store.list_batches(settings.REVIEW_DATABASE_PATH, limit=30)
                  if item["title"] == title), None)
    check("plan saved as draft", status == 200 and batch is not None and batch["status"] == "draft")
    batch_id = batch["batch_id"]
    check("plan retains source assignment", plan_store.get_batch(
        settings.REVIEW_DATABASE_PATH, batch_id)["options"].get("source_assignment_id") == assignment.pk)

    status, _, _ = form_post(f"/teacher/plans/{batch_id}/status/", {"status": "published"})
    check("teacher published plan", status == 200 and plan_store.get_batch(
        settings.REVIEW_DATABASE_PATH, batch_id)["status"] == "published")

    params = urllib.parse.urlencode({"student_id": NAME, "school_name": SCHOOL})
    with urllib.request.urlopen(BASE + "/api/assignments/?" + params, timeout=15) as response:
        assignments = json.load(response).get("assignments") or []
    check("student 1 receives assignment", any(item.get("assignment_id") == assignment.assignment_id
                                                for item in assignments))
    params = urllib.parse.urlencode({"student_id": OTHER, "school_name": SCHOOL})
    with urllib.request.urlopen(BASE + "/api/assignments/?" + params, timeout=15) as response:
        others = json.load(response).get("assignments") or []
    check("student 2 does not receive assignment", not any(item.get("assignment_id") == assignment.assignment_id
                                                           for item in others))
    code, data = student_plan(NAME)
    check("student 1 receives published plan", code == 200 and any(
        item.get("batch_id") == batch_id for item in data.get("items") or []))
    code, data = student_plan(OTHER)
    check("student 2 does not receive plan", code == 200 and not any(
        item.get("batch_id") == batch_id for item in data.get("items") or []))
finally:
    if batch_id:
        plan_store.set_status(settings.REVIEW_DATABASE_PATH, batch_id=batch_id, status="closed")
    if assignment is not None:
        assignment.status = Assignment.Status.CLOSED
        assignment.save(update_fields=("status", "updated_at"))
    for label, passed in checks:
        print(("PASS" if passed else "FAIL") + " " + label)
    print(f"CHECKS={sum(passed for _, passed in checks)}/{len(checks)} assignment={getattr(assignment, 'pk', '')} batch={batch_id}")


