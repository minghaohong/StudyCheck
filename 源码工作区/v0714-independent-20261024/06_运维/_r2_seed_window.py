#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""R2 前置：在隔离目录写入一条**真实的过往作答窗口**记录。

来源与 playback_controller 真实产生的 playback_sessions.json 结构一致：
会话键 = md_sha:video_id:student，字段名与 _local_answer_windows 的读取完全对应。
窗口时间设为「过去」，模拟学生昨天看过视频、今天申请补时的真实场景。
"""
from __future__ import annotations

import hashlib
import json
import sys
import time
from pathlib import Path

PKG = Path(__file__).resolve().parent
sys.path.insert(0, str(PKG))

from services import playback_service  # noqa: E402

MD_PATH = PKG / "user_data" / "data" / "e2e_r2_course.md"
md_sha = playback_service.markdown_sha256(str(MD_PATH))
student = "E2E联调学生"

now = time.time()
started = now - 26 * 3600            # 昨天这个时候
duration = 20 * 60                    # 真实默认 20 分钟作答窗口
record = {
    "student_id": student,
    "markdown_path": str(MD_PATH),
    "video_id": "video-0001",
    "day_key": "day01",
    "learning_session_started_at": started,
    "learning_session_expires_at": started + duration,
}

sessions_path = PKG / "user_data" / "data" / "playback_sessions.json"
payload = json.loads(sessions_path.read_text(encoding="utf-8")) if sessions_path.exists() else {}
sessions = payload.get("sessions") if isinstance(payload, dict) else None
if not isinstance(sessions, dict):
    sessions = {}
key = f"{md_sha}:video-0001:{student}"
sessions[key] = record
payload["sessions"] = sessions
payload.setdefault("version", 1)
sessions_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
print("已写入过往窗口:", key, "| md_sha:", md_sha[:16], "| 过期于",
      time.strftime("%m-%d %H:%M", time.localtime(started + duration)))
