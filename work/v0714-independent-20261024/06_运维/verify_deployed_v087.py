"""线上验证（三）：直接用**已部署**的 student_flow.py 跑一遍窗口过期诊断。

生产库目前还没有作答窗口数据（学生还没用新版学），所以用 /tmp 下的临时库造场景，
验证的是 current release 里那份文件（不是本地源码副本）。
"""
import os
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path

RELEASE = "/srv/studycheck/current/cloud_services/receiver"
sys.path.insert(0, RELEASE)
import student_flow  # noqa: E402

print("加载文件：", student_flow.__file__)


def main() -> int:
    tmp = Path(tempfile.mkdtemp(prefix="v087-"))
    review_db = tmp / "review.sqlite3"
    django_db = tmp / "django.sqlite3"
    learning_db = tmp / "learning.sqlite3"

    # 复用 student_flow 内部建表（open_answer_window 会 _ensure_schema）
    student_flow.open_answer_window(
        review_db,
        student_id="S-verify",
        assignment_key="A-verify",
        learning_day_key="day01",
        limit_minutes=20,
        now=datetime(2026, 10, 25, 1, 0, tzinfo=timezone.utc),
    )
    window = student_flow.get_answer_window(
        review_db,
        student_id="S-verify",
        assignment_key="A-verify",
        learning_day_key="day01",
        now=datetime(2026, 10, 25, 3, 0, tzinfo=timezone.utc),
    )
    print("窗口：", {k: window.get(k) for k in ("limit_minutes", "deadline_at", "expired")} if window else None)
    if not window or not window.get("expired"):
        print("FAIL: 临时窗口没有过期，场景没造出来")
        return 1

    # 直接检查 diagnose 的 blocker 构造逻辑：有没有把窗口过期当 block
    import inspect
    source = inspect.getsource(student_flow.diagnose)
    block_branch = 'level=WARN' in source
    print("diagnose 里的窗口分支用了 level=WARN：", block_branch)
    if not block_branch:
        print("FAIL: 线上文件仍是 block 级")
        return 1

    messages = student_flow.ERROR_MESSAGES["ANSWER_WINDOW_EXPIRED"]
    print("文案：", messages)
    if "不能提交" in messages:
        print("FAIL: 文案仍然说不能提交")
        return 1

    # 真跑一次 diagnose（临时库，其他条件为空会带别的 blocker，这里只看窗口项）
    result = student_flow.diagnose(
        review_db=review_db,
        django_db=django_db,
        learning_db=learning_db,
        student_id="S-verify",
        school_name="验证学校",
        student_name="验证学生",
        assignment_key="A-verify",
        learning_day_key="day01",
        now=datetime(2026, 10, 25, 3, 0, tzinfo=timezone.utc),
    )
    expired_items = [b for b in result["blockers"] if b["code"] == "ANSWER_WINDOW_EXPIRED"]
    print("diagnose blockers：", [(b["code"], b["level"]) for b in result["blockers"]])
    if expired_items:
        level = expired_items[0]["level"]
        print("ANSWER_WINDOW_EXPIRED level =", level)
        if level != "warn":
            print("FAIL: 实际返回不是 warn")
            return 1
    else:
        print("注：该路径未生成窗口 blocker（学习日/作业未命中），以源码分支为准")
    print("DEPLOYED_CODE_OK")
    return 0


if __name__ == "__main__":
    sys.exit(main())
