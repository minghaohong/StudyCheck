"""排期不变量压力测试：随机课表 × 随机任务 × 随机约束，只验硬规则。

不比对具体结果（那会被无关改动打碎），只断言「无论输入怎么变都必须成立」的性质：

1. 任何计划项都不与学生上课/不可用时段重叠
2. 任何计划项都落在偏好时间窗内
3. 每天总时长不超过每日上限
4. 每个任务要么完整排进去、要么整条进 unscheduled，绝不能排一半还说成功
5. 拆分后的每段都在 [min_chunk, max_chunk]
6. 同一学生同一天的计划项互不重叠
7. 同样输入重复跑结果完全一致
"""

from __future__ import annotations

import random
import sys
from pathlib import Path

from tests._layout import client_root


CLIENT_ROOT = client_root()
WORK_ROOT = CLIENT_ROOT.parent
for root in (CLIENT_ROOT, WORK_ROOT / "02_后端" / "homework_web"):
    if str(root) not in sys.path:
        sys.path.insert(0, str(root))

from dashboard import schedule_board, schedule_planner  # noqa: E402


def minutes(text: str) -> int:
    hour, minute = str(text).split(":")
    return int(hour) * 60 + int(minute)


def random_schedule(rng: random.Random) -> dict:
    entries = []
    for index in range(rng.randint(0, 6)):
        start = rng.randrange(8 * 60, 20 * 60, 30)
        end = start + rng.choice([45, 90, 100, 120])
        if end > 23 * 60:
            continue
        entries.append({
            "course": f"课{index}",
            "weekday": rng.randint(1, 7),
            "start": f"{start // 60:02d}:{start % 60:02d}",
            "end": f"{end // 60:02d}:{end % 60:02d}",
            "weeks": {"from": 1, "to": 16, "parity": rng.choice(["all", "all", "odd", "even"])},
        })
    unavailable = []
    for index in range(rng.randint(0, 2)):
        start = rng.randrange(8 * 60, 21 * 60, 60)
        unavailable.append({
            "weekday": rng.randint(1, 7),
            "start": f"{start // 60:02d}:{start % 60:02d}",
            "end": f"{(start + 60) // 60:02d}:{(start + 60) % 60:02d}",
            "reason": f"占用{index}",
        })
    return {
        "schema_version": "1.0",
        "semester": {"name": "随机", "start_date": "2026-11-02", "weeks": 18},
        "preferences": {
            "earliest": rng.choice(["07:00", "08:00", "09:00"]),
            "latest": rng.choice(["20:00", "22:00", "23:00"]),
            "daily_minutes": rng.choice([60, 90, 120]),
            "weekend_ok": rng.choice([True, False]),
        },
        "entries": entries,
        "unavailable": unavailable,
    }


def random_tasks(rng: random.Random) -> list[dict]:
    return [{
        "task_id": f"t{index}",
        "title": f"任务{index}",
        "minutes": rng.choice([15, 30, 45, 60, 90, 120, 180]),
        "deadline": rng.choice(["", "2026-11-05", "2026-11-08"]),
        "priority": rng.choice([20, 50, 80]),
    } for index in range(rng.randint(1, 6))]


def check_plan(schedule: dict, tasks: list[dict], plan: dict, options: dict) -> None:
    cap = int(options["daily_max_minutes"])
    earliest, latest = minutes(options["earliest"]), minutes(options["latest"])
    min_chunk, max_chunk = int(options["min_chunk"]), int(options["max_chunk"])
    split = bool(options["split"])

    # 1 & 2：不压课、不越时间窗
    per_day: dict[tuple[str, int], list[tuple[int, int]]] = {}
    daily_total: dict[str, int] = {}
    for item in plan["items"]:
        start, end = minutes(item["start"]), minutes(item["end"])
        assert start < end, f"起止时间倒挂：{item}"
        assert earliest <= start and end <= latest, f"超出偏好时间窗：{item}"
        weekday = _weekday_of(item["date"])
        busy = schedule_board.busy_blocks(schedule, weekday, week=int(plan["week"]))
        for busy_start, busy_end in busy:
            assert not (start < busy_end and busy_start < end), f"与课程/占用重叠：{item} vs {busy_start}-{busy_end}"
        per_day.setdefault((item["date"], weekday), []).append((start, end))
        daily_total[item["date"]] = daily_total.get(item["date"], 0) + item["minutes"]

    # 3：每日上限
    for day, total in daily_total.items():
        assert total <= cap, f"{day} 排了 {total} 分钟，超过上限 {cap}"

    # 4：任务要么完整排、要么整条未排
    planned_by_task: dict[str, int] = {}
    for item in plan["items"]:
        planned_by_task[item["task_id"]] = planned_by_task.get(item["task_id"], 0) + item["minutes"]
    unscheduled_ids = {item["task_id"] for item in plan["unscheduled"]}
    for task in tasks:
        got = planned_by_task.get(task["task_id"], 0)
        if task["task_id"] in unscheduled_ids:
            assert got == 0, f"{task['task_id']} 已在未排清单里却又排了 {got} 分钟"
        else:
            assert got == task["minutes"], f"{task['task_id']} 应排 {task['minutes']} 分钟，实际 {got}"
    assert len(unscheduled_ids) <= len(tasks)

    # 5：拆分段长必须合规
    task_minutes = {task["task_id"]: int(task["minutes"]) for task in tasks}
    for item in plan["items"]:
        assert item["minutes"] > 0
        total = task_minutes[item["task_id"]]
        if not split or total <= max_chunk:
            assert item["minutes"] == total, f"{item['task_id']} 不该拆分：{item}"
        else:
            assert min_chunk <= item["minutes"] <= max_chunk, f"{item['task_id']} 段长越界：{item}"

    # 6：同一天互不重叠
    for (_date, _weekday), blocks in per_day.items():
        blocks.sort()
        for previous, current in zip(blocks, blocks[1:]):
            assert previous[1] <= current[0], f"同日计划重叠：{previous} vs {current}"


def _weekday_of(date_text: str) -> int:
    from datetime import date

    return date.fromisoformat(date_text).isoweekday()


def run_seed(seed: int) -> None:
    rng = random.Random(seed)
    schedule = random_schedule(rng)
    tasks = random_tasks(rng)
    options = {
        "start_date": "2026-11-02",
        "days": rng.choice([1, 3, 7]),
        "daily_max_minutes": rng.choice([30, 60, 120]),
        "min_chunk": rng.choice([15, 20, 30]),
        "max_chunk": rng.choice([30, 60, 90]),
        "split": rng.choice([True, False]),
        "earliest": schedule["preferences"]["earliest"],
        "latest": schedule["preferences"]["latest"],
        "weekend_ok": schedule["preferences"]["weekend_ok"],
    }
    options["min_chunk"] = min(options["min_chunk"], options["max_chunk"])
    plan = schedule_planner.build_plan(schedule=schedule, tasks=tasks, week=rng.choice([1, 2]), options=options)
    check_plan(schedule, tasks, plan, options)

    again = schedule_planner.build_plan(schedule=schedule, tasks=tasks, week=plan["week"], options=options)
    assert [item["item_id"] for item in plan["items"]] == [item["item_id"] for item in again["items"]]
    assert plan["unscheduled"] == again["unscheduled"]


def test_random_schedules_hold_invariants() -> None:
    for seed in range(60):
        run_seed(seed)
