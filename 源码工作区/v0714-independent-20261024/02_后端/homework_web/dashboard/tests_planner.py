# -*- coding: utf-8 -*-
"""阶段② 排期引擎的回归测试。

锁定的是「学生真的能照着做」的几条硬约束，而不是实现细节：
1. 不同课表 → 同一个任务必然落到不同时间（不能所有学生一张模板）；
2. 每日上限不被突破；
3. 截止日期早的先排、同截止时优先级大的先排；
4. 长任务拆段，每段都在 [min_chunk, max_chunk] 内；
5. split=False 放不下就明确进 unscheduled，绝不假装安排；
6. 完全没有空闲时全部进 unscheduled 且原因非空；
7. 同一输入两次调用 item_id 完全一致（可重复生成、可对比）；
8. weekend_ok=False 时不出现周末。

用 SimpleTestCase：排期是纯函数，不落库，不需要事务。
"""

from __future__ import annotations

from datetime import date

from django.test import SimpleTestCase

from dashboard.schedule_planner import build_plan

# 2026-11-02 是周一，所有用例固定从这天开始，避免「今天」影响断言。
MONDAY = "2026-11-02"


def make_schedule(entries=None, unavailable=None, preferences=None):
    """构造阶段①契约里的最小 payload。"""
    payload = {
        "schema_version": "1.0",
        "semester": {"name": "2026 秋", "start_date": MONDAY, "weeks": 18, "timezone": "Asia/Shanghai"},
        "preferences": {"daily_minutes": 90, "earliest": "08:00", "latest": "18:00", "weekend_ok": True},
        "entries": list(entries or []),
        "unavailable": list(unavailable or []),
    }
    if preferences is not None:
        payload["preferences"] = preferences
    return payload


def course(weekday, start, end, course_name="课程", weeks=None):
    return {
        "id": f"e-{weekday}-{start}",
        "course": course_name,
        "weekday": weekday,
        "start": start,
        "end": end,
        "weeks": weeks or {"from": 1, "to": 16, "parity": "all"},
        "location": "A101",
        "source": "manual",
        "confidence": 1.0,
        "evidence": "",
    }


def task(task_id, minutes, deadline="", priority=0, title=None):
    return {
        "task_id": task_id,
        "title": title or f"任务 {task_id}",
        "minutes": minutes,
        "deadline": deadline,
        "priority": priority,
    }


def base_options(**overrides):
    opts = {
        "start_date": MONDAY,
        "days": 7,
        "daily_max_minutes": 90,
        "min_chunk": 15,
        "max_chunk": 60,
        "split": True,
        "earliest": "08:00",
        "latest": "18:00",
        "weekend_ok": True,
    }
    opts.update(overrides)
    return opts


class SchedulePlannerTests(SimpleTestCase):
    def test_different_schedules_produce_different_slots(self):
        """上午满课的学生只能排到下午；上午空的学生排到早上。"""
        busy_morning = make_schedule([course(1, "08:00", "12:00")])
        free_morning = make_schedule([])
        tasks = [task("t1", 45, deadline="2026-11-06", priority=1)]

        plan_busy = build_plan(schedule=busy_morning, tasks=tasks, week=1, options=base_options())
        plan_free = build_plan(schedule=free_morning, tasks=tasks, week=1, options=base_options())

        self.assertEqual(len(plan_busy["items"]), 1)
        self.assertEqual(len(plan_free["items"]), 1)
        busy_item, free_item = plan_busy["items"][0], plan_free["items"][0]
        self.assertEqual(busy_item["date"], MONDAY)
        self.assertEqual(free_item["date"], MONDAY)
        self.assertGreaterEqual(busy_item["start"], "12:00")
        self.assertEqual(free_item["start"], "08:00")
        self.assertNotEqual((busy_item["date"], busy_item["start"]),
                            (free_item["date"], free_item["start"]))

    def test_daily_max_minutes_is_respected(self):
        """100 分钟任务 + 每日 60 分钟上限 → 必须跨天，且每天不超限。"""
        schedule = make_schedule([])
        plan = build_plan(
            schedule=schedule,
            tasks=[task("t1", 100, deadline="2026-11-06", priority=3)],
            week=1,
            options=base_options(daily_max_minutes=60, max_chunk=60),
        )
        self.assertEqual(plan["totals"]["planned_minutes"], 100)

        per_day = {}
        for item in plan["items"]:
            per_day[item["date"]] = per_day.get(item["date"], 0) + item["minutes"]
        for day, minutes in per_day.items():
            self.assertLessEqual(minutes, 60, f"{day} 超过每日上限：{minutes}")
        self.assertEqual(len(per_day), 2, "100 分钟无法压进一天 60 分钟上限")

    def test_deadline_and_priority_ordering(self):
        """截止早的先占坑；同截止时 priority 大的先占坑。"""
        schedule = make_schedule([])
        tasks = [
            task("late", 30, deadline="2026-11-20", priority=9),
            task("early", 30, deadline="2026-11-05", priority=0),
            task("same_a", 30, deadline="2026-11-05", priority=1),
        ]
        # 上限放到 120 分钟，三个任务落在同一天，才能只看「排序」而不用管跨天。
        plan = build_plan(schedule=schedule, tasks=tasks, week=1,
                          options=base_options(daily_max_minutes=120))
        starts = {item["task_id"]: item["start"] for item in plan["items"]}
        self.assertEqual(starts["same_a"], "08:00", "同截止日期时优先级大的先排")
        self.assertEqual(starts["early"], "08:30", "同截止同优先级时按 task_id 稳定排序")
        self.assertEqual(starts["late"], "09:00", "截止最晚的排最后")

    def test_long_task_is_split_within_chunk_bounds(self):
        """150 分钟 → 3 段 50 分钟，落在 [15, 60] 且同段不重叠。"""
        schedule = make_schedule([])
        plan = build_plan(schedule=schedule, tasks=[task("t1", 150, deadline="2026-11-10")],
                          week=1, options=base_options(max_chunk=60, min_chunk=15, daily_max_minutes=90))
        items = [item for item in plan["items"] if item["task_id"] == "t1"]
        self.assertGreater(len(items), 1, "超过单段上限的任务必须拆分")
        self.assertEqual(sum(item["minutes"] for item in items), 150)
        for item in items:
            self.assertGreaterEqual(item["minutes"], 15)
            self.assertLessEqual(item["minutes"], 60)
            self.assertEqual(item["end"] > item["start"], True, "每段必须有正时长")

        # 同一天同一任务的分段不能重叠（否则学生同一时间要做两件事）。
        for day in {item["date"] for item in items}:
            same_day = sorted((item["start"], item["end"]) for item in items if item["date"] == day)
            for (_, prev_end), (next_start, _) in zip(same_day, same_day[1:]):
                self.assertLessEqual(prev_end, next_start)
        self.assertEqual(plan["totals"]["planned_minutes"], 150)
        self.assertEqual(plan["unscheduled"], [])

    def test_split_disabled_too_long_goes_unscheduled(self):
        """split=False 且超过单段上限 → 明确未排上，不能塞进空闲。"""
        schedule = make_schedule([])
        plan = build_plan(schedule=schedule, tasks=[task("t1", 90, deadline="2026-11-10")],
                          week=1, options=base_options(split=False, max_chunk=60))
        self.assertEqual(plan["items"], [])
        self.assertEqual(len(plan["unscheduled"]), 1)
        entry = plan["unscheduled"][0]
        self.assertEqual(entry["task_id"], "t1")
        self.assertEqual(entry["minutes"], 90)
        self.assertTrue(entry["reason"].strip(), "未排上必须写中文原因")
        self.assertIn("split=False", entry["reason"])
        self.assertEqual(plan["totals"]["planned_minutes"], 0)
        self.assertEqual(plan["totals"]["unscheduled_minutes"], 90)

    def test_no_free_time_marks_everything_unscheduled(self):
        """整天被课程占满 → 所有任务进 unscheduled，reason 非空。"""
        schedule = make_schedule([course(weekday, "08:00", "18:00") for weekday in range(1, 8)])
        tasks = [task("t1", 30, deadline="2026-11-06"), task("t2", 45, deadline="2026-11-07")]
        plan = build_plan(schedule=schedule, tasks=tasks, week=1, options=base_options(days=5))
        self.assertEqual(plan["items"], [])
        self.assertEqual(len(plan["unscheduled"]), 2)
        for entry in plan["unscheduled"]:
            self.assertTrue(entry["reason"].strip())
        self.assertEqual(plan["totals"]["planned_items"], 0)
        self.assertEqual(plan["totals"]["unscheduled_minutes"], 75)

    def test_item_ids_are_deterministic(self):
        """同一输入两次调用，item_id 集合与顺序完全一致。"""
        schedule = make_schedule([course(1, "08:00", "10:00")])
        tasks = [
            task("a", 40, deadline="2026-11-06", priority=2),
            task("b", 75, deadline="2026-11-09", priority=1),
            task("c", 20, deadline="", priority=0),
        ]
        first = build_plan(schedule=schedule, tasks=tasks, week=1, options=base_options())
        second = build_plan(schedule=schedule, tasks=tasks, week=1, options=base_options())
        self.assertEqual([item["item_id"] for item in first["items"]],
                         [item["item_id"] for item in second["items"]])
        self.assertEqual(first, second)
        self.assertEqual(len({item["item_id"] for item in first["items"]}),
                         len(first["items"]), "item_id 必须唯一")
        for item in first["items"]:
            self.assertEqual(len(item["item_id"]), 12)

    def test_weekend_ok_false_skips_weekend(self):
        """weekend_ok=False 时 7 天窗口内只应出现工作日（2026-11-02 周一起）。"""
        schedule = make_schedule([])
        plan = build_plan(schedule=schedule, tasks=[task("t1", 30, deadline="2026-11-10")],
                          week=1, options=base_options(weekend_ok=False))
        self.assertTrue(plan["items"])
        self.assertFalse(plan["unscheduled"])
        for item in plan["items"]:
            self.assertLess(date.fromisoformat(item["date"]).isoweekday(), 6,
                            f"{item['date']} 是周末，不该被排")
        dates = sorted({item["date"] for item in plan["items"]})
        self.assertNotIn("2026-11-07", dates)  # 周六
        self.assertNotIn("2026-11-08", dates)  # 周日

    def test_items_sorted_and_week_echoed(self):
        """输出按 (date, start) 升序，week 原样回显，totals 与明细自洽。"""
        schedule = make_schedule([course(2, "08:00", "16:00")])
        tasks = [task("a", 50, deadline="2026-11-12"), task("b", 50, deadline="2026-11-05")]
        plan = build_plan(schedule=schedule, tasks=tasks, week=1, options=base_options())
        self.assertEqual(plan["week"], 1)
        keys = [(item["date"], item["start"]) for item in plan["items"]]
        self.assertEqual(keys, sorted(keys))
        self.assertEqual(plan["totals"]["planned_items"], len(plan["items"]))
        self.assertEqual(plan["totals"]["planned_minutes"],
                         sum(item["minutes"] for item in plan["items"]))
