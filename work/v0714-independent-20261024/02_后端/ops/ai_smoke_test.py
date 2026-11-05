"""云端模型排期冒烟测试（服务端执行，不写库）。

用法（服务器上）：
    cd /srv/studycheck/current/cloud_services/homework_web
    PYTHONPATH=. /srv/studycheck/runtime/venv/bin/python /path/to/ai_smoke_test.py

它用一份固定的演示课表和任务调用真实模型，打印分到的日期与时段。
调提示词时先跑这个，比在页面上点快得多，也不会碰真实学生数据。
"""

import json
import os
import sys
from pathlib import Path

sys.path.insert(0, "/srv/studycheck/current/cloud_services/homework_web")


def load_env() -> None:
    for line in Path("/srv/studycheck/secrets/staging.env").read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        os.environ.setdefault(key.strip(), value.strip())


def main() -> int:
    load_env()
    from dashboard import schedule_ai

    cfg = schedule_ai.config()
    print("configured:", cfg["configured"], "| model:", cfg["model"], "| base:", cfg["base_url"])

    students = [{
        "school_name": "演示学校",
        "student_name": "演示学生",
        "revision": 1,
        "schedule": {
            "schema_version": "1.0",
            "semester": {"name": "2026 秋", "start_date": "2026-11-02", "weeks": 18},
            "preferences": {"earliest": "08:00", "latest": "22:00", "daily_minutes": 90,
                            "weekend_ok": False},
            "entries": [
                {"course": "高等数学", "weekday": 1, "start": "08:00", "end": "09:40",
                 "weeks": {"from": 1, "to": 16, "parity": "all"}},
                {"course": "大学英语", "weekday": 3, "start": "14:00", "end": "15:40",
                 "weeks": {"from": 1, "to": 16, "parity": "all"}},
            ],
            "unavailable": [],
        },
    }]
    tasks = [
        {"task_id": "t1", "title": "微积分视频", "minutes": 90, "deadline": "2026-11-06", "priority": 50},
        {"task_id": "t2", "title": "英语听力", "minutes": 60, "deadline": "2026-11-08", "priority": 50},
    ]
    window = {"start_date": "2026-11-02", "days": 5, "week": 1,
              "daily_max_minutes": 90, "max_chunk": 60}
    try:
        result = schedule_ai.propose(students=students, tasks=tasks, window=window)
    except schedule_ai.AiUnavailable as exc:
        print("FAILED:", exc.code, str(exc)[:300])
        return 1
    print("engine:", result["engine"], "| model:", result.get("model"))
    for item in result["plans"][0]["plan"]["items"]:
        print(" ", item["date"], item["start"], item["end"], item["minutes"], item["title"])
    print("unscheduled:", result["plans"][0]["plan"]["unscheduled"])
    print("totals:", result["plans"][0]["plan"]["totals"])
    return 0


if __name__ == "__main__":
    sys.exit(main())
