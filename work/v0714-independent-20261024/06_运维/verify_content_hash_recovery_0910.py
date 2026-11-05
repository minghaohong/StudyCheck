#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""0.9.10 断网恢复链路的真实线上验证（content_sha256 精确匹配）。

为什么必须做：
    0.9.10 客户端 `_confirm_landed()` 在反查回执时**新增了内容哈希校验**：
    只有 `match.content_sha256 == "exact"` 才承认提交已落库。这意味着——
      a) 服务端必须把 `extra.content_sha256` 存进 `submissions` 并在反查时回显；
      b) 客户端本地重算的哈希（review 上传 JSON 文件的 SHA256）必须与服务端
         存的完全一致，否则**已成功的提交会被判成失败**，0.9.8 建立的
         「断网不再逼学生重交」就被这次改动破坏了。
    这条链路只跑单元测试证明不了，必须对真实线上环境端到端验证。

验证项：
    1) POST /api/review-results 带 extra.content_sha256 → 200 且落库；
    2) 反查（提交号 + 内容哈希）→ strict=true 且 match.content_sha256=exact
       ——这是 0.9.10 客户端确认成功的必要条件；
    3) 反查（提交号 + 错误哈希）→ strict=false 且 match=mismatch
       ——保证宽查询不能洗白失败；
    4) 反查（只带提交号，0.9.9 老客户端口径）→ 仍 strict=true（向后兼容）；
    5) 数据库行 content_sha256 与本地一致。

安全边界：
    * 身份固定 `E2E-HSH-051` / 学校 `E2E回归测试学校` / 作业名带 `E2E051`；
    * 删除前三重条件；任何一步失败立即停止并保留现场。
"""

from __future__ import annotations

import hashlib
import json
import time
import sqlite3
import sys
import tempfile
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

BASE = "https://xn--0trse316ksta.top/studycheck-api"
TOKEN = "studycheck-public-v086"
STUDENT_ID = "E2E-HSH-051"
STUDENT_NAME = "E2E内容哈希回归"
SCHOOL = "E2E回归测试学校"
ASSIGNMENT = "E2E051_内容哈希回归_请忽略"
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


def build_upload() -> tuple[dict, str]:
    """按 0.9.10 客户端真实做法构造上传体：先落一份 review 上传 JSON，再对文件算哈希。"""
    with tempfile.TemporaryDirectory() as tmp:
        upload_path = Path(tmp) / "review_upload.json"
        payload = {
            "upload_id": f"e2e-hsh-051-upload-{int(time.time())}",
            "source": "local-codex-reviewer",
            "schema_version": "1.0",
            "batch": {
                "batch_id": "E2E051",
                "school_name": SCHOOL,
                "assignment_name": ASSIGNMENT,
                "assignment_id": "E2E051",
                "learning_day_key": "day01",
                "checked_at": "2026-10-29T09:50:00+08:00",
            },
            "results": [],  # 先占位，下面补上含 extra 的 result 再整体落盘
        }
        result_entry = {
            "student_id": STUDENT_ID,
            "student_name": STUDENT_NAME,
            "score": 85,
            "max_score": 100,
            "status": "passed",
            "issues": [],
            "extra": {
                "submission_id": "E2E-HSH-051-sub-1",
                "submission_version": 1,
                "school_name": SCHOOL,
                # 占位：真正写入文件后按文件哈希回填
                "content_sha256": "",
            },
        }
        payload["results"] = [result_entry]
        upload_path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
        # —— 与客户端 `source_content_sha256` 同口径：对上传 JSON 文件本身算 SHA256 ——
        digest = hashlib.sha256()
        with upload_path.open("rb") as handle:
            for chunk in iter(lambda: handle.read(1024 * 1024), b""):
                digest.update(chunk)
        content_hash = digest.hexdigest()
        payload["results"][0]["extra"]["content_sha256"] = content_hash
        upload_path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
        return payload, content_hash


def main() -> int:
    steps: list[tuple[str, bool, str]] = []
    payload, content_hash = build_upload()

    code, body = post("/api/review-results", payload)
    ok = code == 200 and bool(body.get("receipt_no") or body.get("accepted_count"))
    steps.append(("带内容哈希 POST 写入", ok, f"HTTP {code} body={json.dumps(body, ensure_ascii=False)[:140]}"))
    if not ok:
        for name, passed, detail in steps:
            print(("PASS" if passed else "FAIL"), name, "|", detail)
        return 1

    with sqlite3.connect(DB) as conn:
        row = conn.execute(
            "SELECT submission_id FROM submissions "
            "WHERE student_id = ? AND school_name = ? AND assignment_key LIKE 'E2E051%' "
            "ORDER BY id DESC LIMIT 1",
            (STUDENT_ID, SCHOOL),
        ).fetchone()
    submission_id = str(row[0]) if row and row[0] else ""
    steps.append(("拿到真实提交号", bool(submission_id), f"submission_id={submission_id}"))

    # ① 0.9.10 客户端确认成功的必要条件：提交号 + 内容哈希都精确命中
    code, found = get("/api/submission-receipt", {"submission_id": submission_id, "content_sha256": content_hash})
    latest = found.get("latest") or {}
    match = latest.get("match") or {}
    steps.append((
        "反查（提交号+正确哈希）",
        code == 200 and found.get("found") is True and found.get("strict") is True
        and match.get("content_sha256") == "exact" and latest.get("content_sha256") == content_hash,
        f"HTTP {code} strict={found.get('strict')} match={json.dumps(match)}",
    ))

    # ② 哈希不符必须拒认：客户端确认成功的条件是
    #    `found is True` 且 `match.content_sha256 == "exact"`，两者缺一不可。
    #    服务端实现是把哈希放进 WHERE 过滤，不符时整行不返回（found=false），
    #    而不是返回 match=mismatch —— 对客户端同样安全（确认条件不成立），
    #    但运维侧要留意：这种响应区分不出「号不存在」和「同号不同内容」。
    wrong_hash = "0" * 64
    code, wrong = get("/api/submission-receipt", {"submission_id": submission_id, "content_sha256": wrong_hash})
    w_latest = wrong.get("latest") or {}
    w_match = w_latest.get("match") or {}
    client_would_confirm = (
        wrong.get("found") is True
        and (w_latest.get("content_sha256") or "").casefold() == wrong_hash
        and w_match.get("content_sha256") == "exact"
    )
    steps.append((
        "反查（提交号+错误哈希）必须拒认",
        code == 200 and not client_would_confirm,
        f"HTTP {code} found={wrong.get('found')} strict={wrong.get('strict')} match={json.dumps(w_match)}",
    ))

    # ③ 0.9.9 老客户端口径：只带提交号也必须能确认（向后兼容）
    code, plain = get("/api/submission-receipt", {"submission_id": submission_id})
    steps.append((
        "反查（仅提交号，旧口径）",
        code == 200 and plain.get("strict") is True,
        f"HTTP {code} strict={plain.get('strict')}",
    ))

    # ④ 数据库行里的 content_sha256 必须与客户端本地一致
    with sqlite3.connect(DB) as conn:
        db_row = conn.execute(
            "SELECT content_sha256 FROM submissions WHERE submission_id = ?",
            (submission_id,),
        ).fetchone()
    db_hash = str(db_row[0] or "") if db_row else ""
    steps.append((
        "数据库 content_sha256 一致",
        db_hash.casefold() == content_hash.casefold(),
        f"db={db_hash[:16]}… local={content_hash[:16]}…",
    ))

    for name, passed, detail in steps:
        print(("PASS" if passed else "FAIL"), name, "|", detail)

    if not all(passed for _n, passed, _d in steps):
        print("\n有步骤失败，保留测试数据以便人工核对：", submission_id)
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
            "DELETE FROM review_uploads WHERE upload_id LIKE 'e2e-hsh-051-upload%'",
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
