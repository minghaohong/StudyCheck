#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""051 上线后的旧版写入回归（真实线上，只读校验 + 一条带标记的测试提交）。

为什么必须做：
    只验证「8 个查询接口返回 200」证明不了旧客户端还能交作业。旧版真正会做的
    是 **POST /api/review-results**（schema_version=1.0、不带任何新字段）。
    这里就用这份最小 payload 真写一条，然后按提交号反查、按学生查状态、
    直查数据库，最后精确删除。

安全边界：
    * 身份固定为 `E2E-LGC-051`，学校 `E2E回归测试学校`，作业名带 `E2E051`；
    * 删除前三重确认（student_id + school_name + assignment 前缀）；
    * 任何一步失败立即停止，不删除任何东西，留给人工核对。
"""

from __future__ import annotations

import json
import sqlite3
import sys
import urllib.error
import urllib.parse
import time
import urllib.request

BASE = "https://xn--0trse316ksta.top/studycheck-api"
TOKEN = "studycheck-public-v086"          # 0.9.0 自带的公开令牌
STUDENT_ID = "E2E-LGC-051"
STUDENT_NAME = "E2E旧版回归"
SCHOOL = "E2E回归测试学校"
ASSIGNMENT = "E2E051_旧版写入回归_请忽略"
DB = "/srv/studycheck/runtime/data/review_results.sqlite3"


def post(path: str, body: dict) -> tuple[int, dict]:
    request = urllib.request.Request(
        BASE + path,
        data=json.dumps(body).encode(),
        method="POST",
        headers={"Content-Type": "application/json", "Authorization": "Bearer " + TOKEN},
    )
    try:
        with urllib.request.urlopen(request, timeout=25) as response:
            return response.status, json.loads(response.read().decode())
    except urllib.error.HTTPError as exc:
        return exc.code, json.loads(exc.read().decode() or "{}")


def get(path: str, params: dict) -> tuple[int, dict]:
    query = urllib.parse.urlencode({k: v for k, v in params.items() if v})
    request = urllib.request.Request(
        BASE + path + "?" + query,
        headers={"Authorization": "Bearer " + TOKEN},
    )
    with urllib.request.urlopen(request, timeout=25) as response:
        return response.status, json.loads(response.read().decode())


def legacy_payload() -> dict:
    """0.9.0 真实会发的最小结构：没有 extra、没有 submission_version、没有窗口证据。"""
    return {
        # upload_id 必须每次唯一：接收端按 review_uploads 去重，重复 id 会被判
        # duplicate 而不再落 submissions，导致后续步骤全部查不到。
        "upload_id": f"e2e-lgc-051-upload-{int(time.time())}",
        "source": "local-codex-reviewer",
        "schema_version": "1.0",
        "batch": {
            "batch_id": "E2E051",
            "school_name": SCHOOL,
            "assignment_name": ASSIGNMENT,
            "assignment_id": "E2E051",
            "learning_day_key": "day01",
            "checked_at": "2026-10-29T02:30:00+08:00",
        },
        "results": [
            {
                "student_id": STUDENT_ID,
                "student_name": STUDENT_NAME,
                "score": 80,
                "max_score": 100,
                "status": "passed",
                "issues": [],
            }
        ],
    }


def main() -> int:
    steps: list[tuple[str, bool, str]] = []

    code, body = post("/api/review-results", legacy_payload())
    ok = code == 200 and bool(body.get("receipt_no") or body.get("accepted_count"))
    steps.append(("旧版 POST 写入", ok, f"HTTP {code} body={json.dumps(body, ensure_ascii=False)[:160]}"))
    if not ok:
        for name, passed, detail in steps:
            print(("PASS" if passed else "FAIL"), name, "|", detail)
        return 1
    submission_id = ""
    for item in body.get("results") or body.get("items") or []:
        submission_id = str(item.get("submission_id") or "")
        if submission_id:
            break
    receipt_no = str(body.get("receipt_no") or "")
    # 0.9.0 的响应只保证 receipt_no，不保证回传 submission_id；落库口径是
    # "upload_id:student_id"（见 receiver 的 submission_id 生成规则），
    # 这里以数据库为准取真实提交号，避免"查不到自己"。
    with sqlite3.connect(DB) as conn:
        row = conn.execute(
            "SELECT submission_id FROM submissions "
            "WHERE student_id = ? AND school_name = ? AND assignment_key LIKE 'E2E051%' "
            "ORDER BY id DESC LIMIT 1",
            (STUDENT_ID, SCHOOL),
        ).fetchone()
    if row and row[0]:
        submission_id = str(row[0])

    code, found = get("/api/submission-receipt", {"submission_id": submission_id}) if submission_id else (0, {})
    steps.append((
        "按提交号反查（严格）",
        code == 200 and found.get("strict") is True and found.get("latest", {}).get("submission_id") == submission_id,
        f"HTTP {code} strict={found.get('strict')} latest={((found.get('latest') or {}).get('submission_id'))}",
    ))

    code, status = get("/api/status", {"student_id": STUDENT_ID, "school_name": SCHOOL})
    steps.append((
        "按身份查状态",
        code == 200 and int(status.get("count") or 0) >= 1,
        f"HTTP {code} count={status.get('count')}",
    ))

    code, alias = get("/api/status", {"student_id": f"{STUDENT_ID}@{SCHOOL}", "school_name": SCHOOL})
    steps.append((
        "旧写法（姓名@学校）也能查到",
        code == 200 and int(alias.get("count") or 0) >= 1 and alias.get("identity_normalized") is True,
        f"HTTP {code} count={alias.get('count')} normalized={alias.get('identity_normalized')}",
    ))

    with sqlite3.connect(DB) as conn:
        row = conn.execute(
            "SELECT submission_id, student_id, school_name, assignment_key FROM submissions "
            "WHERE student_id = ? AND school_name = ? AND assignment_key LIKE 'E2E051%'",
            (STUDENT_ID, SCHOOL),
        ).fetchone()
    steps.append(("数据库落库", row is not None, f"row={row}"))

    for name, passed, detail in steps:
        print(("PASS" if passed else "FAIL"), name, "|", detail)

    if not all(passed for _n, passed, _d in steps):
        print("\n有步骤失败，保留测试数据以便人工核对：", submission_id, receipt_no)
        return 1

    with sqlite3.connect(DB) as conn:
        before = conn.execute(
            "SELECT COUNT(*) FROM submissions WHERE student_id = ? AND school_name = ?",
            (STUDENT_ID, SCHOOL),
        ).fetchone()[0]
        conn.execute(
            "DELETE FROM submissions WHERE student_id = ? AND school_name = ? AND assignment_key LIKE 'E2E051%'",
            (STUDENT_ID, SCHOOL),
        )
        conn.execute(
            "DELETE FROM review_results WHERE student_id = ? AND school_name = ? AND assignment_key LIKE 'E2E051%'",
            (STUDENT_ID, SCHOOL),
        )
        # review_uploads 必须一起清：它是去重依据，漏清会让下一次回归全部判 duplicate。
        conn.execute(
            "DELETE FROM review_uploads WHERE upload_id LIKE 'e2e-lgc-051-upload%'",
        )
        conn.commit()
        after = conn.execute(
            "SELECT COUNT(*) FROM submissions WHERE student_id = ? AND school_name = ?",
            (STUDENT_ID, SCHOOL),
        ).fetchone()[0]
        left = conn.execute(
            "SELECT COUNT(*) FROM review_results WHERE student_id = ? AND school_name = ?",
            (STUDENT_ID, SCHOOL),
        ).fetchone()[0]
    print(f"\n清理：submissions {before} → {after}，残留 review_results {left}")
    return 0 if after == 0 and left == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
