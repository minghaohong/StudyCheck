#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""0.9.0 ↔ 0.9.9 写入契约回归（真实线上，带标记、跑完精确删除）。

为什么必须两端都测：
    0.9.0 与 0.9.9 的 POST /api/review-results 结构不同：0.9.0 是最小结构
    （schema_version=1.0，无 extra / 无窗口证据），0.9.9 多了 submission_id、
    submission_version、content_sha256、answer_window_evidence 等字段。
    服务端只允许「加字段」，不允许改老字段语义 —— 这里用两份真实形状各写一条，
    任何一边失败都说明兼容破了。

安全：
    * 两个身份分别固定为 E2E-CMP-090 / E2E-CMP-099，学校 E2E兼容测试学校；
    * 作业名带 E2E-CMP 前缀；
    * 删除前三重条件匹配，删除后校验残留为 0。
"""

from __future__ import annotations

import json
import sqlite3
import sys
import urllib.error
import urllib.parse
import urllib.request

BASE = "https://xn--0trse316ksta.top/studycheck-api"
TOKEN = "studycheck-public-v086"
SCHOOL = "E2E兼容测试学校"
ASSIGNMENT = "E2E-CMP_版本兼容回归_请忽略"
DB = "/srv/studycheck/runtime/data/review_results.sqlite3"

CASES = [
    {
        "label": "0.9.0 最小 payload",
        "student_id": "E2E-CMP-090",
        "student_name": "E2E兼容090",
        "upload_id": "e2e-cmp-090-upload",
        "result": {
            "student_id": "E2E-CMP-090",
            "student_name": "E2E兼容090",
            "score": 80,
            "max_score": 100,
            "status": "passed",
            "issues": [],
        },
    },
    {
        "label": "0.9.9 payload（含 extra / 窗口证据）",
        "student_id": "E2E-CMP-099",
        "student_name": "E2E兼容099",
        "upload_id": "e2e-cmp-099-upload",
        "result": {
            "student_id": "E2E-CMP-099",
            "student_name": "E2E兼容099",
            "score": 92,
            "max_score": 100,
            "status": "passed",
            "issues": [],
            "extra": {
                "submission_id": "e2e-cmp-099-sub",
                "submission_version": 1,
                "school_name": SCHOOL,
                "content_sha256": "c" * 64,
                "answer_window_evidence": {
                    "videos": [{"video_id": "v1", "window_state": "expired", "answer_chars": 120}],
                    "submitted_video_ids": ["v1"],
                },
            },
        },
    },
]


def _post(payload: dict) -> tuple[int, dict]:
    request = urllib.request.Request(
        BASE + "/api/review-results",
        data=json.dumps(payload).encode(),
        method="POST",
        headers={"Content-Type": "application/json", "Authorization": "Bearer " + TOKEN},
    )
    try:
        with urllib.request.urlopen(request, timeout=25) as response:
            return response.status, json.loads(response.read().decode())
    except urllib.error.HTTPError as exc:
        return exc.code, json.loads(exc.read().decode() or "{}")


def _get(path: str, params: dict) -> tuple[int, dict]:
    query = urllib.parse.urlencode({k: v for k, v in params.items() if v})
    request = urllib.request.Request(
        BASE + path + "?" + query, headers={"Authorization": "Bearer " + TOKEN}
    )
    with urllib.request.urlopen(request, timeout=25) as response:
        return response.status, json.loads(response.read().decode())


def _payload(case: dict) -> dict:
    return {
        "upload_id": case["upload_id"],
        "source": "local-codex-reviewer",
        "schema_version": "1.0",
        "batch": {
            "batch_id": "E2E-CMP",
            "school_name": SCHOOL,
            "assignment_name": ASSIGNMENT,
            "assignment_id": "E2E-CMP",
            "learning_day_key": "day01",
            "checked_at": "2026-10-29T08:20:00+08:00",
        },
        "results": [case["result"]],
    }


def main() -> int:
    failures = 0
    for case in CASES:
        label = case["label"]
        code, body = _post(_payload(case))
        ok = code == 200 and bool(body.get("receipt_no"))
        print(("PASS" if ok else "FAIL"), label, "写入 |", f"HTTP {code} accepted={body.get('accepted_count')} dup={body.get('duplicate_count')} receipt={body.get('receipt_no')}")
        if not ok:
            failures += 1
            continue

        with sqlite3.connect(DB) as conn:
            row = conn.execute(
                "SELECT submission_id FROM submissions WHERE student_id = ? AND school_name = ? "
                "AND assignment_key LIKE 'E2E-CMP%' ORDER BY id DESC LIMIT 1",
                (case["student_id"], SCHOOL),
            ).fetchone()
        submission_id = str(row[0]) if row else ""
        if not submission_id:
            print("FAIL", label, "落库 | 数据库里找不到这条提交")
            failures += 1
            continue

        code, found = _get("/api/submission-receipt", {"submission_id": submission_id})
        strict = code == 200 and found.get("strict") is True
        print(("PASS" if strict else "FAIL"), label, "回执 |", f"strict={found.get('strict')} latest={(found.get('latest') or {}).get('submission_id')}")
        failures += 0 if strict else 1

        code, status = _get("/api/status", {"student_id": case["student_id"], "school_name": SCHOOL})
        visible = code == 200 and int(status.get("count") or 0) >= 1
        print(("PASS" if visible else "FAIL"), label, "查询 |", f"count={status.get('count')}")
        failures += 0 if visible else 1

    # 精确清理：只删本次两个标记身份 + 本作业前缀
    with sqlite3.connect(DB) as conn:
        ids = tuple(case["student_id"] for case in CASES)
        before = conn.execute(
            "SELECT COUNT(*) FROM submissions WHERE student_id IN (?, ?) AND school_name = ?",
            (*ids, SCHOOL),
        ).fetchone()[0]
        conn.execute(
            "DELETE FROM submissions WHERE student_id IN (?, ?) AND school_name = ? AND assignment_key LIKE 'E2E-CMP%'",
            (*ids, SCHOOL),
        )
        conn.execute(
            "DELETE FROM review_results WHERE student_id IN (?, ?) AND school_name = ? AND assignment_key LIKE 'E2E-CMP%'",
            (*ids, SCHOOL),
        )
        conn.commit()
        left_sub = conn.execute(
            "SELECT COUNT(*) FROM submissions WHERE student_id IN (?, ?) AND school_name = ?",
            (*ids, SCHOOL),
        ).fetchone()[0]
        left_rev = conn.execute(
            "SELECT COUNT(*) FROM review_results WHERE student_id IN (?, ?) AND school_name = ?",
            (*ids, SCHOOL),
        ).fetchone()[0]
    print(f"\n清理：submissions {before} → {left_sub}，review_results 残留 {left_rev}")
    if left_sub or left_rev:
        failures += 1
    print("结果：", "全部通过" if failures == 0 else f"{failures} 项失败")
    return 0 if failures == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
