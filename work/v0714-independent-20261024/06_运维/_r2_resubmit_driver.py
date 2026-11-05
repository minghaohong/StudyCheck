#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""R2 补时申请全链路（客户端侧驱动，真实服务器 051）。

在隔离源码目录内以**真实 0.9.10 代码**驱动 services/resubmit_gate：
  1. 时长边界（<5 / >180 分钟）必须被拒；
  2. 合法申请（30 分钟）→ 真实 POST /api/resubmit-request → pending；
  3. 先行同步计时小账本（0.9.5 的 sync-windows，进度不被覆盖）；
  4. 教师批准由服务端脚本执行（decide_request），客户端 sync_status 拉到批准；
  5. 本地 grant 的时长/起止与服务端批准完全一致（0.9.9 加的 ±2 秒校验）。
身份使用隔离目录里已同步的 E2E 身份（recovery_code 真实存在）。
"""
from __future__ import annotations

import hashlib
import json
import sys
import time
from pathlib import Path

PKG = Path(__file__).resolve().parent
sys.path.insert(0, str(PKG))

from services import resubmit_gate  # noqa: E402

MD_PATH = PKG / "user_data" / "data" / "e2e_r2_course.md"
MD_PATH.write_text("# E2E R2 课程\n用于补时申请全链路验证。\n", encoding="utf-8")
MD_SHA = hashlib.sha256(MD_PATH.read_bytes()).hexdigest()

RECORD = {
    "markdown_path": str(MD_PATH),
    "markdown_sha256": MD_SHA,
    "video_id": "video-0001",
    "day_key": "day01",
    "assignment_key": "E2E-R2_补时全链路_请忽略",
}

ok_all = True
def check(name, cond, detail=""):
    global ok_all; ok_all = ok_all and bool(cond)
    print(("PASS" if cond else "FAIL"), name, "|", str(detail)[:170])

context = resubmit_gate.current_context()
check("身份上下文可用（含回执码）",
      bool(context.get("student_name")) and bool(context.get("school_name"))
      and bool(context.get("recovery_code")),
      {k: (v[:12] + "…" if k == "recovery_code" and v else v) for k, v in context.items()})

# ── 1. 时长边界 ───────────────────────────────────────────
for minutes, tag in ((2, "低于下限"), (200, "高于上限")):
    try:
        resubmit_gate.open_request(RECORD, context, "边界测试", requested_minutes=minutes)
        check(f"{tag}（{minutes} 分钟）必须被拒", False, "竟然成功了")
    except resubmit_gate.ResubmitError as exc:
        check(f"{tag}（{minutes} 分钟）必须被拒",
              exc.code == "INVALID_WINDOW" and "5" in str(exc) and "180" in str(exc),
              f"{exc.code}: {exc}")

# ── 2. 合法申请 → 真实服务器 ──────────────────────────────
result = resubmit_gate.open_request(RECORD, context, "E2E R2 全链路验证", requested_minutes=30)
request = (result or {}).get("request") or {}
check("合法申请（30 分钟）成功且状态 pending",
      bool(result and result.get("ok")) and request.get("status") == "pending"
      and int(request.get("window_seconds") or 0) == 1800,
      {k: request.get(k) for k in ("request_id", "status", "window_seconds")})
request_id = str(request.get("request_id") or "")

# 幂等：pending 期间重复申请 → 返回权威状态而不是新建
again = resubmit_gate.open_request(RECORD, context, "重复申请", requested_minutes=45)
again_req = (again or {}).get("request") or {}
check("pending 期间重复申请被幂等拦截",
      again_req.get("request_id") == request_id and again_req.get("window_seconds") == 1800,
      {k: again_req.get(k) for k in ("request_id", "window_seconds")})

print()
print("request_id =", request_id)
print("（接下来由服务端脚本以教师身份批准，然后回车继续——或直接由同一脚本轮询）")
sys.stdout.flush()

# ── 3. 轮询等待服务端批准（服务端脚本并行执行） ────────────
deadline = time.time() + 120
synced = None
while time.time() < deadline:
    synced = resubmit_gate.sync_status(RECORD, context, force=True)
    req = (synced or {}).get("request") or {}
    if req.get("status") in ("approved", "rejected"):
        break
    time.sleep(3)

req = (synced or {}).get("request") or {}
check("教师批准后客户端同步到 approved",
      req.get("status") == "approved" and int(req.get("window_seconds") or 0) == 1800,
      {k: req.get(k) for k in ("status", "window_seconds", "decided_by", "window_index")})

# ── 4. 本地 grant 与批准一致 ──────────────────────────────
grant = resubmit_gate.latest_grant(RECORD, context)
check("本地生成 grant",
      bool(grant) and grant.get("request_id") == request_id
      and int(grant.get("duration_seconds") or 0) == 1800,
      {k: grant.get(k) for k in ("request_id", "duration_seconds", "window_index")} if grant else None)
active = resubmit_gate.active_grant(RECORD, context)
check("grant 当前处于生效窗口内且通过 ±2 秒校验", bool(active), 
      {k: active.get(k) for k in ("request_id", "duration_seconds", "started_at", "expires_at")} if active else None)
if grant and active:
    span = float(grant["expires_at"]) - float(grant["started_at"])
    check("起止差 == 时长（±2 秒）", abs(span - 1800) <= 2, f"span={span}")

print()
print("R2 客户端侧：", "全部通过 ✅" if ok_all else "仍有失败 ❌")
