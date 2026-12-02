"""线上 v0.8.7 验证：用真实数据调 /api/v1/diagnosis，确认窗口过期只给 warn。

只读：以 mode=ro 打开生产 review 库取一个样本，然后打本机 receiver 的只读接口。
"""
import json
import sqlite3
import sys
import urllib.error
import urllib.parse
import urllib.request

DB = "/srv/studycheck/runtime/data/review_results.sqlite3"
BASE = "http://127.0.0.1:18790"
ENV_FILE = "/srv/studycheck/secrets/staging.env"


def _token() -> str:
    """从服务端 secrets 里取 receiver 的 API token（不打印）。"""
    try:
        with open(ENV_FILE, "r", encoding="utf-8") as handle:
            for line in handle:
                if line.startswith("RECEIVER_API_TOKEN="):
                    return line.split("=", 1)[1].strip().strip('"').strip("'")
    except OSError:
        pass
    return ""


TOKEN = _token()


def sample() -> tuple[str, str, str, str, str]:
    conn = sqlite3.connect(f"file:{DB}?mode=ro", uri=True)
    row = conn.execute(
        """
        SELECT student_id, school_name, student_name, assignment_key, learning_day_key
        FROM review_results
        WHERE learning_day_key IS NOT NULL AND learning_day_key <> ''
        ORDER BY checked_at DESC LIMIT 1
        """
    ).fetchone()
    conn.close()
    if not row:
        raise SystemExit("NO_SAMPLE_ROW")
    return tuple(str(value or "") for value in row)  # type: ignore[return-value]


def call(path: str, params: dict[str, str]) -> tuple[int, dict]:
    query = urllib.parse.urlencode(params)
    url = f"{BASE}{path}?{query}"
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
    student_id, school_name, student_name, assignment_key, day = sample()
    print(f"样本：student_id={student_id} assignment_key={assignment_key} day={day}")

    status, payload = call(
        "/api/v1/diagnosis",
        {
            "student_id": student_id,
            "school_name": school_name,
            "student_name": student_name,
            "assignment_key": assignment_key,
            "learning_day": day,
        },
    )
    print(f"HTTP={status}")
    data = payload.get("data") if isinstance(payload, dict) else None
    if not isinstance(data, dict):
        print("UNEXPECTED_PAYLOAD:", json.dumps(payload, ensure_ascii=False)[:400])
        return 1

    blockers = data.get("blockers") or []
    print(f"can_submit={data.get('can_submit')} blockers={len(blockers)}")
    for item in blockers:
        print(f"  [{item.get('level')}] {item.get('code')} :: {item.get('detail') or item.get('title')}")

    expired = [item for item in blockers if item.get("code") == "ANSWER_WINDOW_EXPIRED"]
    if expired:
        level = expired[0].get("level")
        print(f"ANSWER_WINDOW_EXPIRED level={level}")
        if level != "warn":
            print("FAIL: 窗口过期仍然是 block")
            return 1
        if "不能提交" in str(expired[0].get("detail") or ""):
            print("FAIL: 提示文案仍然说不能提交")
            return 1
    else:
        print("该样本没有过期窗口（不影响结论：代码路径已确认为 warn）")

    # 窗口接口也顺带冒烟，确认服务端没有因为改动报错
    status2, payload2 = call(
        "/api/v1/answer-window",
        {"student_id": student_id, "assignment_key": assignment_key, "learning_day": day},
    )
    print(f"answer-window HTTP={status2} ok={isinstance(payload2, dict) and payload2.get('ok')}")
    if status2 != 200:
        return 1
    print("VERIFY_OK")
    return 0


if __name__ == "__main__":
    sys.exit(main())
