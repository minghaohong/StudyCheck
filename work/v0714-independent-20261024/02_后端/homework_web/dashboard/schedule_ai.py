"""云端模型（爱马仕 / 兼容 OpenAI Chat Completions）的排期建议适配层。

分工
----
模型只做**分配**：每个学生每天做哪些任务、各多少分钟。
具体落到几点几分仍由确定性的 `schedule_planner` 算——模型不擅长也不该决定精确时段，
而且时段必须保证不压课、不超上限。

安全边界
--------
- 没配置模型、超时、HTTP 错误、返回不是 JSON、引用了不存在的任务/学生、
  总量对不上、日期越界 → 一律抛出 `AiUnavailable`，由上层回退到规则引擎并明确告知老师。
- **绝不**把模型输出直接当方案发布；先过 `validate_proposal`，再逐日校验可行性。
"""

from __future__ import annotations

import json
import os
import urllib.error
import urllib.request
from datetime import date, timedelta
from typing import Any

from . import schedule_planner

ENV_BASE_URL = "STUDYCHECK_AI_BASE_URL"
ENV_API_KEY = "STUDYCHECK_AI_API_KEY"
ENV_MODEL = "STUDYCHECK_AI_MODEL"
ENV_TIMEOUT = "STUDYCHECK_AI_TIMEOUT"
ENV_ENABLED = "STUDYCHECK_AI_ENABLED"

DEFAULT_MODEL = "hermes"
DEFAULT_TIMEOUT = 25
MAX_RESPONSE_BYTES = 512 * 1024


class AiUnavailable(RuntimeError):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


def config() -> dict[str, Any]:
    base_url = str(os.environ.get(ENV_BASE_URL) or "").strip().rstrip("/")
    api_key = str(os.environ.get(ENV_API_KEY) or "").strip()
    model = str(os.environ.get(ENV_MODEL) or "").strip() or DEFAULT_MODEL
    try:
        timeout = int(os.environ.get(ENV_TIMEOUT) or DEFAULT_TIMEOUT)
    except ValueError:
        timeout = DEFAULT_TIMEOUT
    enabled = str(os.environ.get(ENV_ENABLED) or "1").strip().lower() not in {"0", "false", "no", "off"}
    return {
        "base_url": base_url,
        "api_key": api_key,
        "model": model,
        "timeout": max(5, min(120, timeout)),
        "enabled": enabled,
        "configured": bool(base_url and api_key) and enabled,
    }


def is_configured() -> bool:
    return bool(config()["configured"])


def preference_hint(preferences: dict[str, Any] | None) -> str:
    """把学生偏好压成一句模型能直接照做的话。

    权重翻译成中文而不是把 0–5 的数字丢给模型：数字没有量纲，模型容易当装饰；
    学生原话一并带上，因为「周三下午有社团」这种约束只存在于自由文本里。
    """
    prefs = preferences if isinstance(preferences, dict) else {}
    weights = prefs.get("weights") if isinstance(prefs.get("weights"), dict) else {}
    parts: list[str] = []
    for key, label in (("morning", "上午"), ("afternoon", "下午"), ("evening", "晚上")):
        value = weights.get(key, 3)
        if value >= 4:
            parts.append(f"{label}优先")
        elif value <= 1:
            parts.append(f"尽量不排{label}")
    weekend = weights.get("weekend", 3)
    if weekend >= 4:
        parts.append("周末优先")
    elif weekend <= 1:
        parts.append("尽量不占周末")
    spread = weights.get("spread", 3)
    if spread >= 4:
        parts.append("每天少排一点、铺开到更多天")
    elif spread <= 2:
        parts.append("集中在少数几天做完")
    notes = str(prefs.get("notes") or "").strip()
    if notes:
        parts.append(f"学生原话「{notes[:80]}」")
    return "；".join(parts)


def build_prompt(*, students: list[dict], tasks: list[dict], window: dict[str, Any]) -> list[dict]:
    """把学生课表压成紧凑文本，避免几万 token 的无关内容。"""
    lines: list[str] = []
    for student in students:
        schedule = student.get("schedule") or {}
        entries = schedule.get("entries") or []
        compact = [
            f"{item.get('weekday')} {item.get('start')}-{item.get('end')}"
            f"({(item.get('weeks') or {}).get('from', 1)}-{(item.get('weeks') or {}).get('to', 18)}周"
            f"{(item.get('weeks') or {}).get('parity', 'all')})"
            for item in entries
            if isinstance(item, dict)
        ]
        hint = preference_hint(schedule.get("preferences"))
        lines.append(
            f"- {student['school_name']} / {student['student_name']}："
            + ("、".join(compact) if compact else "没有课，全天空闲")
            + (f"｜偏好：{hint}" if hint else "")
        )

    task_lines = [
        f"- {task['task_id']}：{task['title']}，共 {task['minutes']} 分钟"
        + (f"，截止 {task['deadline']}" if task.get("deadline") else "")
        for task in tasks
    ]
    system = (
        "你是学习计划分配助手。只允许使用给定的 student 与 task_id，不得编造。\n"
        "输出必须是 JSON，不要任何解释文字，结构：\n"
        '{"students":[{"student_name":"","school_name":"","days":'
        '[{"date":"YYYY-MM-DD","tasks":[{"task_id":"","minutes":30}]}],'
        '"unscheduled":[{"task_id":"","reason":""}]}]}\n'
        "规则：每天总分钟不得超过 daily_max；任务可拆成多天，但每个任务的分钟数合计必须等于总量；"
        "日期必须落在窗口内且该学生当天有空；排不进的任务放进 unscheduled 并写中文原因。"
        "学生偏好（优先/避开某些时段、周末、集中或分散）是**倾向**不是硬约束："
        "在满足上面所有规则的前提下尽量照顾；照顾不到也不必解释，绝不要为了偏好破规则。"
    )
    user = (
        f"窗口：{window['start_date']} 起 {window['days']} 天，第 {window['week']} 周，"
        f"每人每天上限 {window['daily_max_minutes']} 分钟，单段上限 {window['max_chunk']} 分钟。\n"
        f"学生课表：\n" + "\n".join(lines) + "\n\n任务：\n" + "\n".join(task_lines)
    )
    return [
        {"role": "system", "content": system},
        {"role": "user", "content": user},
    ]


def call_model(messages: list[dict], *, settings: dict[str, Any] | None = None) -> str:
    settings = settings or config()
    if not settings["configured"]:
        raise AiUnavailable("AI_NOT_CONFIGURED",
                            "还没有配置云端模型；请在服务端设置 STUDYCHECK_AI_BASE_URL / API_KEY / MODEL。")
    body = json.dumps({
        "model": settings["model"],
        "messages": messages,
        "temperature": 0.2,
        # 推理类模型（如 deepseek-v4-flash）会先花 token 思考；上限太小会只剩思考、正文为空。
        "max_tokens": 2000,
        "response_format": {"type": "json_object"},
    }, ensure_ascii=False).encode("utf-8")
    request = urllib.request.Request(
        settings["base_url"] + "/chat/completions", data=body,
        headers={
            "Content-Type": "application/json",
            "Authorization": f"Bearer {settings['api_key']}",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=settings["timeout"]) as response:
            raw = response.read(MAX_RESPONSE_BYTES)
    except urllib.error.HTTPError as exc:
        detail = ""
        try:
            detail = exc.read().decode("utf-8", "replace")[:200]
        except OSError:
            pass
        raise AiUnavailable("AI_HTTP_ERROR", f"模型接口返回 HTTP {exc.code}：{detail}") from exc
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise AiUnavailable("AI_UNREACHABLE", f"连不上模型接口：{exc}") from exc
    try:
        payload = json.loads(raw.decode("utf-8"))
    except (ValueError, UnicodeDecodeError) as exc:
        raise AiUnavailable("AI_BAD_RESPONSE", "模型返回的不是 JSON。") from exc
    choices = payload.get("choices") if isinstance(payload, dict) else None
    if not isinstance(choices, list) or not choices:
        raise AiUnavailable("AI_BAD_RESPONSE", "模型返回结构缺少 choices。")
    message = choices[0].get("message") if isinstance(choices[0], dict) else None
    content = message.get("content") if isinstance(message, dict) else None
    if not isinstance(content, str) or not content.strip():
        raise AiUnavailable("AI_EMPTY", "模型返回了空内容。")
    return content


def parse_proposal(text: str) -> dict[str, Any]:
    raw = str(text or "").strip()
    if raw.startswith("```"):
        raw = raw.strip("`")
        raw = raw.split("\n", 1)[-1] if "\n" in raw else raw
    try:
        payload = json.loads(raw)
    except ValueError as exc:
        raise AiUnavailable("AI_BAD_JSON", "模型输出不是合法 JSON。") from exc
    if not isinstance(payload, dict) or not isinstance(payload.get("students"), list):
        raise AiUnavailable("AI_BAD_SHAPE", "模型输出缺少 students 列表。")
    return payload


def validate_proposal(proposal: dict[str, Any], *, students: list[dict], tasks: list[dict],
                      window: dict[str, Any]) -> dict[str, Any]:
    """严格校验模型输出；任何越界都判为不可用，宁可回退也不能默默排错。"""
    wanted = {(item["school_name"], item["student_name"]) for item in students}
    task_minutes = {task["task_id"]: int(task["minutes"]) for task in tasks}
    start = date.fromisoformat(window["start_date"])
    allowed_dates = {(start + timedelta(days=offset)).isoformat() for offset in range(int(window["days"]))}
    cap = int(window["daily_max_minutes"])

    result: dict[str, Any] = {"students": [], "warnings": []}
    seen: set[tuple[str, str]] = set()
    for raw in proposal.get("students") or []:
        if not isinstance(raw, dict):
            continue
        key = (str(raw.get("school_name") or ""), str(raw.get("student_name") or ""))
        if key not in wanted:
            raise AiUnavailable("AI_UNKNOWN_STUDENT", f"模型提到了不在范围内的学生：{key[1]}。")
        if key in seen:
            raise AiUnavailable("AI_DUPLICATE_STUDENT", f"学生在结果里出现了两次：{key[1]}。")
        seen.add(key)
        days: list[dict[str, Any]] = []
        allocated: dict[str, int] = {}
        for day in raw.get("days") or []:
            if not isinstance(day, dict):
                continue
            day_text = str(day.get("date") or "")
            if day_text not in allowed_dates:
                raise AiUnavailable("AI_DATE_OUT_OF_WINDOW", f"{day_text} 不在安排窗口内。")
            day_tasks: list[dict[str, Any]] = []
            day_total = 0
            for item in day.get("tasks") or []:
                if not isinstance(item, dict):
                    continue
                task_id = str(item.get("task_id") or "")
                if task_id not in task_minutes:
                    raise AiUnavailable("AI_UNKNOWN_TASK", f"模型编造了任务：{task_id}。")
                try:
                    minutes = int(item.get("minutes") or 0)
                except (TypeError, ValueError):
                    raise AiUnavailable("AI_BAD_MINUTES", f"{task_id} 的分钟数不是整数。")
                if minutes <= 0:
                    raise AiUnavailable("AI_BAD_MINUTES", f"{task_id} 的分钟数必须大于 0。")
                day_total += minutes
                allocated[task_id] = allocated.get(task_id, 0) + minutes
                day_tasks.append({"task_id": task_id, "minutes": minutes})
            if day_total > cap:
                raise AiUnavailable("AI_OVER_DAILY_CAP",
                                    f"{day_text} 安排了 {day_total} 分钟，超过每日上限 {cap}。")
            if day_tasks:
                days.append({"date": day_text, "tasks": day_tasks})

        unscheduled = [
            {"task_id": str(item.get("task_id") or ""), "reason": str(item.get("reason") or "")[:120]}
            for item in (raw.get("unscheduled") or []) if isinstance(item, dict)
        ]
        for item in unscheduled:
            if item["task_id"] not in task_minutes:
                raise AiUnavailable("AI_UNKNOWN_TASK", f"未排清单里出现未知任务：{item['task_id']}。")
        for task_id, total in allocated.items():
            if total != task_minutes[task_id]:
                raise AiUnavailable(
                    "AI_MINUTES_MISMATCH",
                    f"{task_id} 分配了 {total} 分钟，与任务总量 {task_minutes[task_id]} 不一致。",
                )
        missed = [task_id for task_id in task_minutes if task_id not in allocated
                  and task_id not in {item["task_id"] for item in unscheduled}]
        for task_id in missed:
            # 模型漏排的任务不能凭空消失，记成未排并让老师看见。
            unscheduled.append({"task_id": task_id, "reason": "模型没有给这个任务安排时间"})
        result["students"].append({
            "school_name": key[0], "student_name": key[1],
            "days": days, "unscheduled": unscheduled,
        })
    missing = wanted - seen
    for school, name in missing:
        raise AiUnavailable("AI_MISSING_STUDENT", f"模型漏掉了学生：{name}（{school}）。")
    return result


def build_plans(*, students: list[dict], tasks: list[dict], window: dict[str, Any],
                proposal: dict[str, Any]) -> list[dict[str, Any]]:
    """把「每天做哪些任务」变成实际时段：每天单独跑一次规则引擎，保证可行。"""
    by_key = {(item["school_name"], item["student_name"]): item for item in students}
    task_by_id = {task["task_id"]: task for task in tasks}
    plans: list[dict[str, Any]] = []
    for entry in proposal["students"]:
        student = by_key[(entry["school_name"], entry["student_name"])]
        items: list[dict[str, Any]] = []
        unscheduled = list(entry["unscheduled"])
        for day in entry["days"]:
            day_tasks = [
                {**task_by_id[item["task_id"]], "minutes": item["minutes"]}
                for item in day["tasks"]
            ]
            plan = schedule_planner.build_plan(
                schedule=student.get("schedule") or {}, tasks=day_tasks, week=int(window["week"]),
                options={
                    "start_date": day["date"], "days": 1,
                    "daily_max_minutes": window["daily_max_minutes"],
                    "max_chunk": window["max_chunk"], "split": True,
                },
            )
            for item in plan["items"]:
                if item["date"] != day["date"]:
                    # 当天放不下却排到了别天：视为未排，别偷偷改学生的日子。
                    unscheduled.append({"task_id": item["task_id"], "reason": "当天没有足够的连续空闲"})
                    continue
                items.append(item)
            for item in plan["unscheduled"]:
                unscheduled.append({"task_id": item["task_id"], "reason": item["reason"]})
        items.sort(key=lambda value: (value["date"], value["start"]))
        plans.append({
            "student_name": entry["student_name"],
            "school_name": entry["school_name"],
            "revision": int(student.get("revision") or 0),
            "plan": {
                "items": items,
                "unscheduled": _dedupe_unscheduled(unscheduled),
                "totals": {
                    "planned_minutes": sum(item["minutes"] for item in items),
                    "planned_items": len(items),
                    "unscheduled_minutes": sum(
                        int(task_by_id.get(item["task_id"], {}).get("minutes") or 0)
                        for item in unscheduled
                    ),
                },
                "week": int(window["week"]),
                "engine": "ai",
            },
        })
    return plans


def _dedupe_unscheduled(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    seen: dict[str, dict[str, Any]] = {}
    for item in items:
        seen.setdefault(str(item.get("task_id") or ""), item)
    return list(seen.values())


def propose(*, students: list[dict], tasks: list[dict], window: dict[str, Any]) -> dict[str, Any]:
    """完整链路：提示词 → 模型 → 校验 → 落时段。失败一律抛 AiUnavailable。"""
    messages = build_prompt(students=students, tasks=tasks, window=window)
    text = call_model(messages)
    proposal = parse_proposal(text)
    checked = validate_proposal(proposal, students=students, tasks=tasks, window=window)
    plans = build_plans(students=students, tasks=tasks, window=window, proposal=checked)
    return {"engine": "ai", "model": config()["model"], "plans": plans, "warnings": checked["warnings"]}
