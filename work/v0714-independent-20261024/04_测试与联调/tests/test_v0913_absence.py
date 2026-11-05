"""学生自助报备（无需审批）+ 周日不排 + 周日补课。

三条规则要一起成立才说得通：
1. 报备描述的是事实，写进去就生效，不经过审批；
2. 默认不占周日，因为周日是学生唯一的整块缓冲；
3. 想补进度时，周日是**显式**的例外，必须由学生自己挑。
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

from tests._layout import client_root

CLIENT_ROOT = client_root()
WORK_ROOT = CLIENT_ROOT.parent
WEB_ROOT = WORK_ROOT / "02_后端" / "homework_web"
RECEIVER_ROOT = WORK_ROOT / "02_后端" / "receiver"
for root in (CLIENT_ROOT, WEB_ROOT, RECEIVER_ROOT):
    if str(root) not in sys.path:
        sys.path.insert(0, str(root))

from dashboard import plan_store, schedule_planner, schedule_store  # noqa: E402


def schedule_payload(*, prefs: dict | None = None) -> dict:
    return {
        "schema_version": "1.0",
        "semester": {"name": "2026 秋", "start_date": "2026-11-02", "weeks": 18},
        "preferences": {
            "earliest": "08:00", "latest": "22:00", "daily_minutes": 90,
            "weekend_ok": True, **(prefs or {}),
        },
        "entries": [
            {"course": "高等数学", "weekday": 1, "start": "08:00", "end": "09:40",
             "weeks": {"from": 1, "to": 16, "parity": "all"}},
        ],
        "unavailable": [],
    }


def make_batch(database: Path, items: list[dict], *, student: str = "张三") -> dict:
    batch = plan_store.create_batch(
        database, title="第 1 周任务", week=1, start_date="2026-11-02",
        options={"daily_max_minutes": 90, "max_chunk": 60, "split": True}, created_by="老师",
        plans=[{"student_name": student, "school_name": "示例学校",
                "plan": {"items": items, "unscheduled": []}}],
    )
    plan_store.set_status(database, batch_id=batch["batch_id"], status="published")
    return batch


def item(key: str, day: str, start: str = "10:00", end: str = "11:00",
         status: str = "planned") -> dict:
    return {"item_id": key, "task_id": key, "title": f"任务{key}", "date": day,
            "start": start, "end": end, "minutes": 60, "status": status}


def short_item(key: str, day: str, start: str = "10:00", end: str = "10:30") -> dict:
    """30 分钟的小任务：用来验证「都能补上」的场景，不被每日上限卡住。"""
    return {"item_id": key, "task_id": key, "title": f"任务{key}", "date": day,
            "start": start, "end": end, "minutes": 30, "status": "planned"}


def mine(database: Path, *, student: str = "张三") -> dict[str, dict]:
    return {entry["task_id"]: entry for entry in plan_store.items_for_student(
        database, student_name=student, school_name="示例学校",
    )}


@pytest.fixture()
def db(tmp_path: Path) -> Path:
    database = tmp_path / "review.sqlite3"
    plan_store.init_tables(database)
    plan_store.init_absence_tables(database)
    return database


# --------------------------------------------------------------------------- #
# 周日默认不排
# --------------------------------------------------------------------------- #

def test_sunday_is_skipped_by_default() -> None:
    """默认不往周日排：一整周的窗口里不应出现 isoweekday()==7。"""
    tasks = [{"task_id": f"t{i}", "title": f"任务{i}", "minutes": 60,
              "deadline": "", "priority": 1} for i in range(8)]
    plan = schedule_planner.build_plan(
        schedule=schedule_payload(), tasks=tasks, week=1,
        options={"start_date": "2026-11-02", "days": 7, "daily_max_minutes": 90, "split": False},
    )
    assert plan["items"], "周日不排不代表排不出来"
    assert all(item["date"] != "2026-11-08" for item in plan["items"])
    # 2026-11-08 是周日；同一窗口里周六仍然可排。
    assert any(item["date"] == "2026-11-07" for item in plan["items"])


def test_skip_weekdays_can_be_overridden_explicitly() -> None:
    """需要时（例如学生自己要补课）可以显式打开周日。"""
    plan = schedule_planner.build_plan(
        schedule=schedule_payload(),
        tasks=[{"task_id": "t1", "title": "补课", "minutes": 60, "deadline": "", "priority": 1}],
        week=1,
        options={"start_date": "2026-11-08", "days": 1, "skip_weekdays": [], "split": False},
    )
    assert plan["items"] and plan["items"][0]["date"] == "2026-11-08"


def test_sunday_setting_accepts_string_and_list() -> None:
    """界面上可能是 "7"、[7]、"6,7"，三种写法都不能静默失效。"""
    base = schedule_payload()
    assert schedule_planner._resolve_options(base, {})["skip_weekdays"] == [7]
    assert schedule_planner._resolve_options(base, {"skip_weekdays": "6,7"})["skip_weekdays"] == [6, 7]
    assert schedule_planner._resolve_options(base, {"skip_weekdays": [7]})["skip_weekdays"] == [7]
    assert schedule_planner._resolve_options(base, {"skip_weekdays": []})["skip_weekdays"] == []


# --------------------------------------------------------------------------- #
# 报备：写进去就生效
# --------------------------------------------------------------------------- #

def test_report_absence_moves_the_days_items_immediately(db: Path) -> None:
    make_batch(db, [item("a", "2026-11-03"), item("b", "2026-11-03", "14:00", "15:00")])
    result = plan_store.report_absence(
        db, student_name="张三", school_name="示例学校",
        dates=["2026-11-03"], reason="发烧回家", schedule=schedule_payload(),
    )
    assert result["moved"] == 2
    assert result["unscheduled"] == []
    assert all(entry["date"] != "2026-11-03" for entry in mine(db).values())


def test_absence_is_recorded_without_any_approval(db: Path) -> None:
    """报备即记录：没有 status=pending 这一步，学生不需要等谁点同意。"""
    make_batch(db, [item("a", "2026-11-03")])
    plan_store.report_absence(
        db, student_name="张三", school_name="示例学校",
        dates=["2026-11-03"], reason="回家", schedule=schedule_payload(),
    )
    records = plan_store.list_absences(db, student_name="张三", school_name="示例学校")
    assert len(records) == 1
    assert records[0]["date"] == "2026-11-03"
    assert records[0]["reason"] == "回家"
    assert records[0]["source"] == "student"
    assert "status" not in records[0], "报备没有审批状态，别让界面误以为要等批准"


def test_absence_without_plan_items_still_records(db: Path) -> None:
    """那天本来就没任务，报备也要留痕——老师需要知道这个学生当天不在。"""
    result = plan_store.report_absence(
        db, student_name="张三", school_name="示例学校",
        dates=["2026-11-03"], reason="家里有事", schedule=schedule_payload(),
    )
    assert result["moved"] == 0
    assert len(plan_store.list_absences(db, student_name="张三", school_name="示例学校")) == 1


def test_repeat_absence_on_same_day_does_not_duplicate(db: Path) -> None:
    plan_store.report_absence(db, student_name="张三", school_name="示例学校",
                              dates=["2026-11-03"], reason="第一次", schedule=schedule_payload())
    plan_store.report_absence(db, student_name="张三", school_name="示例学校",
                              dates=["2026-11-03"], reason="改了理由", schedule=schedule_payload())
    records = plan_store.list_absences(db, student_name="张三", school_name="示例学校")
    assert len(records) == 1
    assert records[0]["reason"] == "改了理由"


def test_absence_keeps_completed_items_in_place(db: Path) -> None:
    """已经做完的项不能因为报备被搬走，否则学生的完成记录会凭空消失。"""
    make_batch(db, [item("done", "2026-11-03", status="done")])
    plan_store.report_absence(
        db, student_name="张三", school_name="示例学校",
        dates=["2026-11-03"], schedule=schedule_payload(),
    )
    assert mine(db)["done"]["date"] == "2026-11-03"
    assert mine(db)["done"]["status"] == "done"


def test_multi_day_absence(db: Path) -> None:
    make_batch(db, [item("a", "2026-11-03"), item("b", "2026-11-04")])
    result = plan_store.report_absence(
        db, student_name="张三", school_name="示例学校",
        dates=["2026-11-03", "2026-11-04"], schedule=schedule_payload(),
    )
    assert sorted(result["dates"]) == ["2026-11-03", "2026-11-04"]
    assert all(entry["date"] not in {"2026-11-03", "2026-11-04"} for entry in mine(db).values())


def test_absence_rejects_bad_date(db: Path) -> None:
    with pytest.raises(plan_store.PlanError) as excinfo:
        plan_store.report_absence(db, student_name="张三", school_name="示例学校",
                                  dates=["11/03"], schedule=schedule_payload())
    assert excinfo.value.code == "BAD_DATE"


def test_absence_rejects_empty_dates(db: Path) -> None:
    with pytest.raises(plan_store.PlanError) as excinfo:
        plan_store.report_absence(db, student_name="张三", school_name="示例学校",
                                  dates=[], schedule=schedule_payload())
    assert excinfo.value.code == "EMPTY_DATES"


def test_absence_without_identity_is_rejected(db: Path) -> None:
    with pytest.raises(plan_store.PlanError) as excinfo:
        plan_store.report_absence(db, student_name="", school_name="示例学校",
                                  dates=["2026-11-03"])
    assert excinfo.value.code == "INVALID_IDENTITY"


def test_absence_does_not_touch_other_students(db: Path) -> None:
    make_batch(db, [item("mine", "2026-11-03")], student="张三")
    make_batch(db, [item("other", "2026-11-03")], student="李四")
    plan_store.report_absence(db, student_name="张三", school_name="示例学校",
                              dates=["2026-11-03"], schedule=schedule_payload())
    assert mine(db, student="李四")["other"]["date"] == "2026-11-03"


def test_absence_reports_why_items_could_not_move(db: Path) -> None:
    """后面几天一点空都没有时，必须把「挪不动」说出来，不能假装已重排。"""
    busy = schedule_payload()
    busy["entries"] = [
        {"course": f"占满{day}", "weekday": day, "start": "00:00", "end": "23:59",
         "weeks": {"from": 1, "to": 18, "parity": "all"}}
        for day in range(1, 8)
    ]
    make_batch(db, [item("a", "2026-11-03")])
    result = plan_store.report_absence(
        db, student_name="张三", school_name="示例学校",
        dates=["2026-11-03"], reason="全天没空", schedule=busy, days=5,
    )
    assert result["moved"] == 0
    assert result["notes"], "挪不动要给出人能看懂的原因"
    assert mine(db)["a"]["date"] == "2026-11-03", "挪不动就留在原位，不能删任务"


# --------------------------------------------------------------------------- #
# 周日补课
# --------------------------------------------------------------------------- #

def test_fill_sunday_moves_unfinished_items_to_sunday(db: Path) -> None:
    make_batch(db, [short_item("a", "2026-11-02"), short_item("b", "2026-11-03")])
    result = plan_store.fill_sunday(
        db, student_name="张三", school_name="示例学校",
        sunday_date="2026-11-08", schedule=schedule_payload(),
    )
    assert result["moved"] == 2
    assert all(entry["date"] == "2026-11-08" for entry in mine(db).values())


def test_fill_sunday_respects_daily_cap_and_says_what_is_left(db: Path) -> None:
    """周日的每日上限照样生效：补不完的留在原处并写清原因，不能凭空吞掉。"""
    make_batch(db, [item("a", "2026-11-02"), item("b", "2026-11-03")])
    result = plan_store.fill_sunday(
        db, student_name="张三", school_name="示例学校",
        sunday_date="2026-11-08", schedule=schedule_payload(),
    )
    assert result["moved"] == 1
    assert result["unscheduled"], "补不完的部分要出现在 unscheduled 里"
    assert sum(1 for entry in mine(db).values() if entry["date"] != "2026-11-08") == 1


def test_fill_sunday_only_accepts_sunday(db: Path) -> None:
    make_batch(db, [item("a", "2026-11-02")])
    with pytest.raises(plan_store.PlanError) as excinfo:
        plan_store.fill_sunday(db, student_name="张三", school_name="示例学校",
                               sunday_date="2026-11-07", schedule=schedule_payload())
    assert excinfo.value.code == "NOT_SUNDAY"


def test_fill_sunday_leaves_done_items_alone(db: Path) -> None:
    make_batch(db, [item("done", "2026-11-02", status="done"), item("late", "2026-11-03")])
    result = plan_store.fill_sunday(
        db, student_name="张三", school_name="示例学校",
        sunday_date="2026-11-08", schedule=schedule_payload(),
    )
    assert result["moved"] == 1
    items = mine(db)
    assert items["done"]["date"] == "2026-11-02"
    assert items["late"]["date"] == "2026-11-08"


def test_fill_sunday_can_target_specific_items(db: Path) -> None:
    make_batch(db, [item("a", "2026-11-02", "10:00", "11:00"),
                    item("b", "2026-11-02", "14:00", "15:00")])
    picked = [entry["item_id"] for entry in mine(db).values() if entry["task_id"] == "a"]
    result = plan_store.fill_sunday(
        db, student_name="张三", school_name="示例学校",
        sunday_date="2026-11-08", item_ids=picked, schedule=schedule_payload(),
    )
    assert result["moved"] == 1
    assert mine(db)["a"]["date"] == "2026-11-08"
    assert mine(db)["b"]["date"] == "2026-11-02", "没点名的项不该被一起搬走"


def test_fill_sunday_with_nothing_due_is_a_noop(db: Path) -> None:
    make_batch(db, [item("a", "2026-11-20")])
    result = plan_store.fill_sunday(
        db, student_name="张三", school_name="示例学校",
        sunday_date="2026-11-08", schedule=schedule_payload(),
    )
    assert result["moved"] == 0
    assert result["reason"] == "没有需要补的内容"


def test_fill_sunday_works_even_if_student_opted_out_of_weekends(db: Path) -> None:
    """学生课表里写了「周末不排」，也不能挡住他自己发起的周日补课。

    这是实测出来的缺陷：补课只清了 skip_weekdays，没覆盖 weekend_ok，
    结果学生一勾「周末不排」就永远补不了课，而且系统还告诉他是「窗口内没有可排日期」。
    """
    make_batch(db, [item("a", "2026-11-02")])
    result = plan_store.fill_sunday(
        db, student_name="张三", school_name="示例学校",
        sunday_date="2026-11-08", schedule=schedule_payload(prefs={"weekend_ok": False}),
    )
    assert result["moved"] == 1
    assert mine(db)["a"]["date"] == "2026-11-08"


def test_fill_sunday_respects_sunday_classes(db: Path) -> None:
    """周日有课（比如补课/实验）时，不能把任务排到课上。"""
    schedule = schedule_payload()
    schedule["entries"].append(
        {"course": "周日实验", "weekday": 7, "start": "08:00", "end": "18:00",
         "weeks": {"from": 1, "to": 18, "parity": "all"}}
    )
    make_batch(db, [item("a", "2026-11-02")])
    result = plan_store.fill_sunday(
        db, student_name="张三", school_name="示例学校",
        sunday_date="2026-11-08", schedule=schedule,
    )
    assert result["moved"] == 1
    entry = mine(db)["a"]
    assert entry["start"] >= "18:00", f"不能压周日课：{entry}"


# --------------------------------------------------------------------------- #
# HTTP：学生端自助
# --------------------------------------------------------------------------- #

@pytest.fixture()
def server(tmp_path: Path, monkeypatch):
    import threading
    import urllib.error
    import urllib.request

    from receiver_server import ReceiverConfig, ReceiverHandler, ReceiverHTTPServer, init_db
    from student_profile_store import bind_profile, init_profile_tables

    database = tmp_path / "receiver.sqlite3"
    init_db(database)
    init_profile_tables(database)
    plan_store.init_tables(database)
    plan_store.init_absence_tables(database)
    schedule_store.init_tables(database)
    # 重排要读学生课表；没课表时后端会退回「没有空闲」，测试就测不到真实路径。
    schedule_store.save_schedule(database, student_name="张三", school_name="示例学校",
                                 payload=schedule_payload())
    code = bind_profile(database, "张三", "示例学校")["recovery_code"]
    make_batch(database, [item("a", "2026-11-03"), item("b", "2026-11-04")])

    httpd = ReceiverHTTPServer(("127.0.0.1", 0), ReceiverHandler)
    httpd.config = ReceiverConfig(
        host="127.0.0.1", port=0, database_path=database,
        api_token="test-token", admin_token="admin-token",
        auto_close_after_final=False, auto_close_time="00:00",
        auto_close_check_interval_seconds=60,
    )
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()

    def post(payload: dict) -> dict:
        request = urllib.request.Request(
            f"http://127.0.0.1:{httpd.server_address[1]}/api/study-plan",
            data=json.dumps(payload).encode(),
            headers={"Content-Type": "application/json", "Authorization": "Bearer test-token"},
            method="POST",
        )
        with urllib.request.urlopen(request, timeout=5) as response:
            return json.loads(response.read())

    def post_error(payload: dict):
        try:
            return post(payload), 200
        except urllib.error.HTTPError as exc:
            return json.loads(exc.read()), exc.code

    try:
        yield {"post": post, "post_error": post_error, "database": database,
               "base": {"student_name": "张三", "school_name": "示例学校", "recovery_code": code}}
    finally:
        httpd.shutdown()
        httpd.server_close()
        thread.join(timeout=3)


def test_http_report_absence_takes_effect_without_approval(server) -> None:
    base = server["base"]
    result = server["post"]({
        **base, "action": "report-absence",
        "dates": ["2026-11-03"], "reason": "发烧",
    })
    assert result["ok"] is True
    assert result["moved"] == 1
    assert result["absences"][0]["date"] == "2026-11-03"
    # 返回的 items 已经是重排后的，学生不用再拉一次才知道结果。
    assert all(entry["date"] != "2026-11-03" for entry in result["items"])


def test_http_absences_are_listed_for_the_student(server) -> None:
    base = server["base"]
    server["post"]({**base, "action": "report-absence", "dates": ["2026-11-03"], "reason": "回家"})
    listed = server["post"]({**base, "action": "absences"})
    assert [entry["date"] for entry in listed["absences"]] == ["2026-11-03"]


def test_http_fill_sunday(server) -> None:
    base = server["base"]
    result = server["post"]({
        **base, "action": "fill-sunday", "date": "2026-11-08",
    })
    assert result["ok"] is True
    # 两个 60 分钟任务、每日上限 90：只能补一个，剩下的必须出现在 unscheduled 里。
    assert result["moved"] == 1
    assert result["unscheduled"]
    on_sunday = [entry for entry in result["items"] if entry["date"] == "2026-11-08"]
    assert len(on_sunday) == 1


def test_http_fill_sunday_rejects_non_sunday(server) -> None:
    body, status = server["post_error"]({
        **server["base"], "action": "fill-sunday", "date": "2026-11-07",
    })
    assert status == 400
    assert body["error_code"] == "NOT_SUNDAY"


def test_http_absence_requires_valid_date(server) -> None:
    body, status = server["post_error"]({
        **server["base"], "action": "report-absence", "dates": ["明天"],
    })
    assert status == 400
    assert body["error_code"] == "BAD_DATE"
