"""学生偏好权重：软偏好必须「有得选时才生效」，且绝不破坏硬约束。

这一层的风险点不是「权重没生效」，而是**为了迎合偏好去破硬规则**：
比如学生把上午设成 5，引擎也不能把任务排进上午的课里。
所以每个偏好用例都配一条「硬约束仍然成立」的断言。
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

from tests._layout import client_root

CLIENT_ROOT = client_root()
WORK_ROOT = CLIENT_ROOT.parent
for root in (CLIENT_ROOT, WORK_ROOT / "02_后端" / "homework_web"):
    if str(root) not in sys.path:
        sys.path.insert(0, str(root))

from dashboard import schedule_planner  # noqa: E402
from services import schedule_model  # noqa: E402


def clock(text: str) -> int:
    hour, minute = str(text).split(":")
    return int(hour) * 60 + int(minute)


def payload(*, weights: dict | None = None, entries: list[dict] | None = None,
            notes: str = "", earliest: str = "08:00", latest: str = "22:30",
            weekend_ok: bool = True, daily_minutes: int = 90) -> dict:
    return {
        "semester": {"name": "2026 秋", "start_date": "2026-11-02", "weeks": 18},
        "preferences": {
            "earliest": earliest, "latest": latest, "weekend_ok": weekend_ok,
            "daily_minutes": daily_minutes, "notes": notes, "weights": weights or {},
        },
        "entries": entries or [],
        "unavailable": [],
    }


def course(name: str, weekday: int, start: str, end: str) -> dict:
    return {
        "course": name, "weekday": weekday, "start": start, "end": end,
        "weeks": {"from": 1, "to": 16, "parity": "all"}, "location": "",
    }


TASK_60 = [{"task_id": "t1", "title": "微积分视频", "minutes": 60, "deadline": "", "priority": 1}]
OPTS = {"start_date": "2026-11-02", "days": 3, "daily_max_minutes": 90, "split": False}


def plan_for(schedule: dict, tasks: list[dict] | None = None, **overrides) -> dict:
    options = dict(OPTS) | overrides
    return schedule_planner.build_plan(
        schedule=schedule, tasks=tasks or TASK_60, week=1, options=options,
    )


# --------------------------------------------------------------------------- #
# 权重生效
# --------------------------------------------------------------------------- #

def test_default_weights_keep_the_old_behaviour() -> None:
    """不填权重 = 全部中立 → 仍按「当日最早可用空闲」，老的排期结果不变。"""
    from services import schedule_model as model

    schedule = payload()
    assert model.normalize(schedule)["preferences"]["weights"] == {
        "morning": 3, "afternoon": 3, "evening": 3, "weekend": 3, "spread": 3,
    }
    item = plan_for(schedule)["items"][0]
    assert item["start"] == "08:00"


def test_evening_preference_moves_the_task_to_evening() -> None:
    """学生说「晚上效率高」，同一天有整段空闲时应排到 18:00 之后。"""
    item = plan_for(payload(weights={"evening": 5, "morning": 1, "afternoon": 2}))["items"][0]
    assert clock(item["start"]) >= 18 * 60
    assert "晚上" in item["reason"], "排期原因要说清是按偏好选的，否则学生以为系统没看"


def test_morning_preference_beats_later_free_time() -> None:
    """上午有课占掉早段，上午权重高时仍应尽量靠前，而不是拖到下午。"""
    schedule = payload(
        weights={"morning": 5, "afternoon": 2, "evening": 1},
        entries=[course("高等数学", 1, "08:00", "09:40")],
    )
    item = plan_for(schedule)["items"][0]
    assert item["start"] == "09:40"
    assert "上午" not in item["reason"] or "偏好" in item["reason"]


def test_zero_weight_band_is_still_used_when_it_is_the_only_choice() -> None:
    """权重是软的：学生写「别排晚上」，但可排窗口只剩晚上时仍要排上，不能整周空着。"""
    schedule = payload(
        weights={"evening": 0, "morning": 0, "afternoon": 0},
        earliest="19:00", latest="21:00",
    )
    plan = plan_for(schedule, earliest="19:00", latest="21:00")
    assert plan["items"], "全部权重为 0 不代表不能排"
    assert plan["items"][0]["start"] == "19:00"


def _weekday_squeeze_vs_weekend() -> dict:
    """工作日只剩 13:00–14:00 一小时，周末整段空着——用来观察周末权重。"""
    return payload(
        weights={}, earliest="12:00", latest="18:00",
        entries=[
            course("午间课", 1, "12:00", "13:00"),
            course("午后课", 1, "14:00", "18:00"),
            course("满课", 2, "12:00", "18:00"),
            course("满课", 3, "12:00", "18:00"),
            course("满课", 4, "12:00", "18:00"),
            course("满课", 5, "12:00", "18:00"),
        ],
    )


def test_weekend_weight_zero_prefers_weekdays() -> None:
    """周末权重 0 → 宁可挤在工作日那一小时，也不占周末。"""
    schedule = _weekday_squeeze_vs_weekend()
    schedule["preferences"]["weights"] = {"weekend": 0}
    plan = plan_for(schedule, earliest="12:00", latest="18:00", days=7, daily_max_minutes=90)
    assert plan["items"][0]["date"] == "2026-11-02"


def test_weekend_weight_high_picks_the_roomy_weekend() -> None:
    """周末权重拉高 → 避开工作日的碎片时间，挪到整段空着的周六。"""
    schedule = _weekday_squeeze_vs_weekend()
    schedule["preferences"]["weights"] = {"weekend": 5}
    plan = plan_for(schedule, earliest="12:00", latest="18:00", days=7, daily_max_minutes=90)
    assert plan["items"][0]["date"] == "2026-11-07"


def test_high_spread_uses_more_days_low_spread_packs_them() -> None:
    """spread 高 → 每天少排一点铺开；spread 低 → 尽量压在少数几天。"""
    tasks = [
        {"task_id": f"t{i}", "title": f"任务{i}", "minutes": 30, "deadline": "", "priority": 1}
        for i in range(4)
    ]
    options = {"start_date": "2026-11-02", "days": 4, "daily_max_minutes": 90, "split": False}
    packed = schedule_planner.build_plan(
        schedule=payload(weights={"spread": 1}), tasks=tasks, week=1, options=options,
    )
    spread = schedule_planner.build_plan(
        schedule=payload(weights={"spread": 5}), tasks=tasks, week=1, options=options,
    )
    assert len({item["date"] for item in spread["items"]}) > len({item["date"] for item in packed["items"]})


# --------------------------------------------------------------------------- #
# 偏好绝不能破坏硬约束
# --------------------------------------------------------------------------- #

def test_high_band_weight_never_overlaps_a_class() -> None:
    """上午权重拉满，也不能排进上午的课里。"""
    schedule = payload(
        weights={"morning": 5, "afternoon": 0, "evening": 0},
        entries=[course("高等数学", 1, "08:00", "11:00")],
    )
    plan = plan_for(schedule, days=1, daily_max_minutes=240)
    blocks = [(clock(e["start"]), clock(e["end"])) for e in schedule["entries"]]
    for item in plan["items"]:
        begin, end = clock(item["start"]), clock(item["end"])
        assert all(end <= start or begin >= finish for start, finish in blocks), item


def test_preference_never_exceeds_daily_cap() -> None:
    """偏好只影响「选哪个位置」，不能把每日上限顶破。"""
    plan = plan_for(
        payload(weights={"evening": 5}),
        tasks=[{"task_id": "t1", "title": "长任务", "minutes": 240, "deadline": "", "priority": 1}],
        daily_max_minutes=60,
    )
    per_day: dict[str, int] = {}
    for item in plan["items"]:
        per_day[item["date"]] = per_day.get(item["date"], 0) + item["minutes"]
    assert all(total <= 60 for total in per_day.values())


def test_preference_does_not_change_unscheduled_honesty() -> None:
    """排不上依然如实进 unscheduled，不会因为「有偏好」就假装排上了。"""
    schedule = payload(
        weights={"evening": 5},
        entries=[course("占满", 1, "00:00", "23:59")],
    )
    plan = plan_for(schedule, days=1)
    assert plan["items"] == []
    assert plan["unscheduled"][0]["reason"]


# --------------------------------------------------------------------------- #
# 输入清洗与确定性
# --------------------------------------------------------------------------- #

@pytest.mark.parametrize("raw, expected", [
    ({"evening": 9}, 5),
    ({"evening": -3}, 0),
    ({"evening": "4"}, 4),
    ({"evening": "abc"}, 3),
    ({"evening": None}, 3),
])
def test_weight_values_are_clamped(raw: dict, expected: int) -> None:
    weights = schedule_model.normalize(payload(weights=raw))["preferences"]["weights"]
    assert weights["evening"] == expected


def test_unknown_weight_keys_are_dropped() -> None:
    """拼错的键不能悄悄留下，否则以后有人以为它生效。"""
    weights = schedule_model.normalize(payload(weights={"night": 5}))["preferences"]["weights"]
    assert "night" not in weights
    assert set(weights) == {"morning", "afternoon", "evening", "weekend", "spread"}


def test_notes_are_kept_but_do_not_make_plans_nondeterministic() -> None:
    """自由描述只给人和 AI 看，规则引擎不解析它——两次结果必须逐字节一致。"""
    schedule = payload(notes="晚上效率高，周末尽量留白", weights={"evening": 5})
    first = plan_for(schedule)
    second = plan_for(schedule)
    assert [item["item_id"] for item in first["items"]] == [item["item_id"] for item in second["items"]]
    assert schedule_model.normalize(schedule)["preferences"]["notes"] == "晚上效率高，周末尽量留白"


def test_notes_are_truncated_not_rejected() -> None:
    """超长描述截断而不是报错，学生写多了不该被拦住。"""
    notes = schedule_model.normalize(payload(notes="晚上" * 300))["preferences"]["notes"]
    assert len(notes) <= 200


def test_fingerprint_changes_when_only_weights_change() -> None:
    """偏好也是课表内容：权重变了要能同步到云端，否则学生改完等于没改。"""
    base = payload(weights={"evening": 1})
    changed = payload(weights={"evening": 5})
    assert schedule_model.fingerprint(base) != schedule_model.fingerprint(changed)
