#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""R2 服务端侧：以教师身份批准 E2E 补时申请（真实 051 环境真实库）。"""
import json
import sys
import time

sys.path.insert(0, "/srv/studycheck/current/cloud_services/homework_web")
from dashboard import resubmit_store  # noqa: E402

DB = "/srv/studycheck/runtime/data/review_results.sqlite3"
IDENTITY_NAME = "E2E联调学生"

# 找到该学生最新的 pending 申请
pending = resubmit_store.list_requests(DB, status="pending", limit=200)
mine = [r for r in pending if r.get("student_name") == IDENTITY_NAME]
print("pending 中属于 E2E联调学生 的申请:", len(mine))
for r in mine:
    print("  ", {k: r.get(k) for k in ("request_id", "window_seconds", "reason", "assignment_key")})

if not mine:
    print("NO_PENDING")
    sys.exit(2)

results = []
for r in mine:
    out = resubmit_store.decide_request(
        DB, request_id=r["request_id"], decision="approved",
        teacher_name="E2E教师(接管验证)", teacher_note="R2 全链路自动批准",
    )
    results.append(out)
    span = (float(out["grant_expires_at"]) - float(out["grant_started_at"])) if out.get("grant_expires_at") else 0
    print("APPROVED", out["request_id"], "window_seconds=", out["window_seconds"],
          "span=", round(span, 1), "window_index=", out.get("window_index"))

print(json.dumps([{k: r.get(k) for k in ("request_id", "status", "window_seconds")} for r in results],
                 ensure_ascii=False))
