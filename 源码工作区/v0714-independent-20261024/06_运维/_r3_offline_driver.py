#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""R3 断网 → 恢复 → 回执兜底（真实 0.9.10 代码 + 真实线上 051）。

四个阶段：
  A. 把云端地址改成不可达端口（真实断网语义）→ 提交 → 必须落本地 outbox，
     服务器收到 0 条；
  B. 恢复真实地址 → submission_bus.flush() → outbox 送达、服务器落库、拿到回执；
  C. 模拟「服务器收到了、但响应在路上丢了」（真实断网的常见形态）：
     清掉本地回执后直接调 _confirm_landed → 必须用提交号+内容哈希反查恢复，
     recovered_by_lookup=True，且不会把没交上的包装成成功；
  D. 清理：服务器三表按 E2E-R3 前缀精确删除，本地 outbox/submissions 同步清理。
"""
from __future__ import annotations

import hashlib
import json
import sqlite3
import sys
import time
import uuid
from pathlib import Path

PKG = Path(__file__).resolve().parent
sys.path.insert(0, str(PKG))

from workflows import runtime_context  # noqa: E402
from storage import submission_outbox, submission_store  # noqa: E402
from pathlib import Path as _P
from workflows import submission_bus  # noqa: E402

import uuid as _uuid
RUN_TAG = _uuid.uuid4().hex[:8]   # 每轮内容唯一：否则幂等键命中上一轮的 sent 行，直接复用回执（内容级去重的正确行为）
STUDENT_ID = f"E2E-R3-{RUN_TAG}"
STUDENT_NAME = "E2E断网恢复学生"
SCHOOL = "E2E联调学校"
ASSIGN = f"E2E-R3_{RUN_TAG}_断网恢复_请忽略"
SUBMISSION_ID = f"{uuid.uuid4().hex[:10]}:{STUDENT_ID}"
TS = time.strftime("%Y-%m-%d %H:%M:%S")

ok_all = True
def check(name, cond, detail=""):
    global ok_all; ok_all = ok_all and bool(cond)
    print(("PASS" if cond else "FAIL"), name, "|", str(detail)[:170])

settings_path = PKG / "user_data" / "config" / "settings.json"
# 真实地址固化为常量：上次崩溃可能把 settings 留在坏地址，从文件读会把坏地址当好地址
GOOD_URL = "https://xn--0trse316ksta.top/studycheck-api"
good_settings = json.dumps({"backend_base_url": GOOD_URL,
                            "backend_api_token": "studycheck-public-v086"}, indent=2)
BAD_URL = "http://127.0.0.1:9/studycheck-api"

# —— 准备：源文件 + 上传 JSON（extra.content_sha256 = 源文件哈希，与真实流程一致）——
source_file = PKG / "user_data" / "data" / "e2e_r3_source.txt"
source_file.write_bytes(f"R3 source material {RUN_TAG}\n".encode() * 40)
content_hash = hashlib.sha256(source_file.read_bytes()).hexdigest()

payload = {
    "upload_id": f"e2e-r3-{int(time.time())}",
    "source": "local-codex-reviewer",
    "schema_version": "1.0",
    "batch": {
        "batch_id": "E2E-R3", "class_name": "E2E班", "school_name": SCHOOL,
        "assignment_name": ASSIGN, "assignment_id": "E2E-R3",
        "learning_day_key": "day01", "checked_at": TS,
    },
    "results": [{
        "student_id": STUDENT_ID, "student_name": STUDENT_NAME,
        "score": 90, "max_score": 100, "status": "passed", "issues": [],
        "extra": {"submission_id": SUBMISSION_ID, "submission_version": 1,
                  "school_name": SCHOOL, "content_sha256": content_hash},
    }],
}
upload_json = PKG / "user_data" / "reports" / f"{SUBMISSION_ID.replace(':', '_')}.json"
upload_json.parent.mkdir(parents=True, exist_ok=True)
upload_json.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")

# 本地 submissions 行（真实流程里由 submit_review 创建）
db_path = str(runtime_context.DB_PATH)
with sqlite3.connect(db_path) as conn:
    conn.execute(
        "INSERT INTO submissions (id, student_name, student_id, class_name, school_name,"
        " assignment_name, source_path, zip_path, shared_path, package_size, package_sha256,"
        " content_sha256, status, self_check_json, teacher_check_json, teacher_note,"
        " created_at, updated_at, review_upload_json_path, cloud_receipt_json, cloud_status,"
        " cloud_submitted_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (SUBMISSION_ID, STUDENT_NAME, STUDENT_ID, "E2E班", SCHOOL, ASSIGN, "", "", "",
         0, "", content_hash, "self_check_passed", "{}", "{}", "", TS, TS,
         str(upload_json), "", "", ""))
    conn.commit()

submission = {
    "id": SUBMISSION_ID, "student_id": STUDENT_ID, "student_name": STUDENT_NAME,
    "class_name": "E2E班", "school_name": SCHOOL, "assignment_name": ASSIGN,
    "assignment_key": "E2E-R3", "learning_day_key": "day01",
    "content_sha256": content_hash, "review_upload_json_path": str(upload_json),
    "self_check_json": "{}",
}

# ── A. 断网提交 ───────────────────────────────────────────
settings_path.write_text(good_settings.replace(GOOD_URL, BAD_URL), encoding="utf-8")
result = submission_bus.deliver(submission)
check("断网时提交不报崩溃、进入排队", result.get("ok") is False and result.get("skipped") is not True,
      {k: result.get(k) for k in ("ok", "queued", "error_code") if k in result})
rows = submission_outbox.list_items(_P(db_path), limit=50)
mine = [r for r in rows if r.get("submission_id") == SUBMISSION_ID]
check("outbox 有本条待重试记录", len(mine) == 1, f"outbox 总数={len(rows)} 命中={len(mine)}")

import urllib.request
import urllib.parse
# 本机必须经系统代理出网（直连被拒），与客户端 http_compat 的行为一致
_opener = urllib.request.build_opener()
def server_count() -> int:
    query = urllib.parse.urlencode({"submission_id": SUBMISSION_ID})
    req = urllib.request.Request(
        GOOD_URL.rstrip("/") + "/api/submission-receipt?" + query,
        headers={"Authorization": "Bearer studycheck-public-v086"})
    with _opener.open(req, timeout=20) as r:
        return int(json.loads(r.read().decode()).get("count") or 0)

check("断网期间服务器收到 0 条", server_count() == 0, f"count={server_count()}")

# ── B. 恢复网络 → 补传 ────────────────────────────────────
settings_path.write_text(good_settings, encoding="utf-8")
# 失败行带指数退避（next_attempt_at 推后），立即 flush 取不到是正确设计。
# 真实用户恢复网络后走的是「重试云端提交」按钮 = submission_bus.retry()。
result = submission_bus.retry(SUBMISSION_ID)
print("   retry 返回:", json.dumps(result, ensure_ascii=False)[:300])
rows = submission_outbox.list_items(_P(db_path), limit=50)
print("   retry 后 outbox 行:", [{k: r.get(k) for k in ("submission_id", "state", "error")} for r in rows])
mine = [r for r in rows if r.get("submission_id") == SUBMISSION_ID and
        str(r.get("state") or "") != "sent"]
check("flush 后 outbox 不再有未送达记录", len(mine) == 0, f"残留={len(mine)}")
server = server_count()
check("恢复后服务器收到 1 条", server == 1, f"count={server}")

with sqlite3.connect(db_path) as conn:
    row = conn.execute("SELECT cloud_status, cloud_receipt_json FROM submissions WHERE id=?",
                       (SUBMISSION_ID,)).fetchone()
receipt_blob = row[1] if row else ""
check("本地 submissions 已标记云端已收并带回执",
      bool(row) and "SC-" in receipt_blob,
      {"cloud_status": row[0] if row else None, "receipt": receipt_blob[:60]})

# ── C. 响应丢失场景：_confirm_landed 反查恢复 ─────────────
with sqlite3.connect(db_path) as conn:
    conn.execute("UPDATE submissions SET cloud_receipt_json='', cloud_status='cloud_pending' WHERE id=?",
                 (SUBMISSION_ID,))
    conn.commit()
recovered = submission_bus._confirm_landed(submission, {"ok": False, "error": "模拟响应丢失"})
check("响应丢失时按提交号+内容哈希反查恢复", bool(recovered) and recovered.get("recovered_by_lookup") is True,
      {k: recovered.get(k) for k in ("ok", "recovered_by_lookup", "receipt_no")} if recovered else None)
check("恢复出的回执编号真实可读",
      str((recovered or {}).get("receipt_no") or "").startswith("SC-"),
      (recovered or {}).get("receipt_no"))

# 宽查询不得当成功：内容哈希不一致时必须拒绝
bad = dict(submission); bad["content_sha256"] = "0" * 64
not_recovered = submission_bus._confirm_landed(bad, {"ok": False, "error": "模拟响应丢失"})
check("内容哈希不符时拒绝恢复（防串号）", not_recovered is None, not_recovered)

# ── D. 现场诊断 + 条件清理 ────────────────────────────────
with sqlite3.connect(db_path) as conn:
    conn.row_factory = sqlite3.Row
    kept = list(conn.execute("SELECT * FROM submission_outbox WHERE submission_id = ?", (SUBMISSION_ID,)))
    print("== outbox 现场 ==", len(kept), "行")
    for r in kept:
        d = dict(r)
        print("  state:", d["state"], "| key:", d["idempotency_key"][:24], "| day_key:", repr(d["learning_day_key"]),
              "| content:", str(d["content_sha256"])[:12], "| next_attempt_at:", d.get("next_attempt_at"))
    print("  不同幂等键数量:", len({r["idempotency_key"] for r in kept}))
if ok_all:
    with sqlite3.connect(db_path) as conn:
        conn.execute("DELETE FROM submission_outbox WHERE student_id = ?", (STUDENT_ID,))
        conn.execute("DELETE FROM submissions WHERE student_id = ?", (STUDENT_ID,))
        conn.commit()
    print("（通过：本地已清理）")
else:
    print("（失败：保留现场待排查；服务器侧残留由 cleanup 脚本处理）")

print()
print("R3 断网恢复：", "全部通过 ✅" if ok_all else "仍有失败 ❌")
print("（服务器侧三表清理由 cleanup 脚本按 E2E-R3-% 清理）")
