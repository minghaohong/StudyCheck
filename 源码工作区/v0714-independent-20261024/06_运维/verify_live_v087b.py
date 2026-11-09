"""线上验证（二）：找一条真实的「作答窗口已过期」样本，调 /api/v1/diagnosis 看 level。"""
import json
import sqlite3
import sys
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone

DB = "/srv/studycheck/runtime/data/review_results.sqlite3"
BASE = "http://127.0.0.1:18790"
ENV_FILE = "/srv/studycheck/secrets/staging.env"


def token() -> str:
    try:
        with open(ENV_FILE, "r", encoding="utf-8") as handle:
            for line in handle:
                if line.startswith("RECEIVER_API_TOKEN="):
                    return line.split("=", 1)[1].strip().strip('"').strip("'")
    except OSError:
        pass
    return ""


TOKEN = token()


def call(path: str, params: dict[str, str]) -> tuple[int, dict]:
    url = f"{BASE}{path}?{urllib.parse.urlencode(params)}"
    request = urllib.request.Request(url)
    if TOKEN:
        request.add_header("Authorization", f"Bearer {TOKEN}")
        request.add_header("X-Api-Token", TOKEN)
    try:
        with urllib.request.urlopen(request, timeout=20) as response:
            return response.status, json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        return exc.code, json.loads(exc.read().decode("utf-8") or "{}")


def main() -> int:
    conn = sqlite3.connect(f"file:{DB}?mode=ro", uri=True)
    tables = {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    print("表：", sorted(t for t in tables if "window" in t or t in {"answer_windows", "video_answer_windows"}))

    candidates: list[tuple] = []
    if "answer_windows" in tables:
        cols = [row[1] for row in conn.execute("PRAGMA table_info(answer_windows)")]
        print("answer_windows 列：", cols)
        deadline_col = "extended_deadline_at" if "extended_deadline_at" in cols else "deadline_at"
        rows = conn.execute(
            f"SELECT student_id, assignment_key, learning_day_key, {deadline_col}, status "
            f"FROM answer_windows ORDER BY rowid DESC LIMIT 200"
        ).fetchall()
        now = datetime.now(timezone.utc)
        for row in rows:
            raw = str(row[3] or "")
            try:
                moment = datetime.fromisoformat(raw.replace("Z", "+00:00"))
                if moment.tzinfo is None:
                    moment = moment.replace(tzinfo=timezone.utc)
            except ValueError:
                continue
            if moment <= now:
                candidates.append(row)
    if "video_answer_windows" in tables:
        cols2 = [row[1] for row in conn.execute("PRAGMA table_info(video_answer_windows)")]
        print("video_answer_windows 列：", cols2)

    print(f"过期窗口样本数：{len(candidates)}")
    if not candidates:
        print("NO_EXPIRED_WINDOW_SAMPLE")
        return 0

    student_id, assignment_key, day, deadline, status = candidates[0]
    print(f"样本：student={student_id} assignment={assignment_key} day={day} deadline={deadline} status={status}")

    code, payload = call(
        "/api/v1/diagnosis",
        {
            "student_id": str(student_id),
            "assignment_key": str(assignment_key),
            "learning_day": str(day or ""),
        },
    )
    print("HTTP=", code)
    data = payload.get("data") if isinstance(payload, dict) else {}
    blockers = (data or {}).get("blockers") or []
    print("can_submit=", (data or {}).get("can_submit"), "blockers=", len(blockers))
    for item in blockers:
        print(f"  [{item.get('level')}] {item.get('code')} :: {item.get('detail') or item.get('title')}")

    expired = [item for item in blockers if item.get("code") == "ANSWER_WINDOW_EXPIRED"]
    if not expired:
        print("该样本未命中 ANSWER_WINDOW_EXPIRED（可能窗口属于别的学习日）")
        return 0
    level = expired[0].get("level")
    detail = str(expired[0].get("detail") or "")
    print(f"ANSWER_WINDOW_EXPIRED level={level} detail={detail}")
    if level != "warn":
        print("FAIL: 线上仍然是 block")
        return 1
    if "不能提交" in detail:
        print("FAIL: 文案仍然说不能提交")
        return 1
    print("LIVE_WINDOW_WARN_OK")
    return 0


if __name__ == "__main__":
    sys.exit(main())
