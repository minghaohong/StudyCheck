import json
import re
import sqlite3
from collections import defaultdict
from datetime import datetime
from pathlib import Path

BASE = Path(__file__).parent
DB = BASE / "studycheck-review-complete-20261101.sqlite3"
ROSTER = BASE / "个人作业MD汇总_逐集版_20261030.md"
OUT_MD = BASE.parent / "05_文档" / "StudyCheck_个人逐集云端进度深度分析_20261101.md"
OUT_JSON = BASE / "wechat_personal_episode_messages_20261101.json"


def to_float(value):
    try:
        return float(value or 0)
    except (TypeError, ValueError):
        return 0.0


def is_watched(item):
    summary = item.get("watch_summary") or {}
    return (
        item.get("completed") is True
        or to_float(summary.get("effective_watch_ratio")) >= 0.85
        or to_float(summary.get("max_position_ratio")) >= 0.90
    )


def item_time(item):
    summary = item.get("watch_summary") or {}
    return str(summary.get("last_event_at") or item.get("updated_at") or "")


def parse_roster():
    text = ROSTER.read_text(encoding="utf-8-sig")
    directions = {}
    current = None
    for line in text.splitlines():
        match = re.match(r"## (26-[A-Z]+-\d{3}) ", line)
        if match:
            current = match.group(1)
        if current and line.startswith("> 学员编号："):
            direction = re.search(r"方向：([^\n]+)", line)
            if direction:
                directions[current] = direction.group(1).strip()
    roster = []
    for line in text.splitlines():
        match = re.match(r"\| (26-(?:GH|XH|GL|FD)-\d{3}) \| ([^|]+) \| ([^|]+) \| (\d+) \|", line)
        if not match:
            continue
        ident, name, school, expected = match.groups()
        raw = directions.get(ident, "")
        group = "电子学习小组" if raw.startswith(("E1", "E2", "电子")) else "计算机学习小组"
        full_school = {"广航": "广州航海学院", "新华": "广州新华学院", "广理": "广州理工学院", "佛大": "佛山大学"}.get(school, school)
        roster.append({"id": ident, "name": name.strip(), "school": full_school, "expected": int(expected), "group": group})
    assert len(roster) == 79, len(roster)
    return roster


def load_profiles():
    connection = sqlite3.connect(DB)
    connection.row_factory = sqlite3.Row
    profiles = defaultdict(list)
    for row in connection.execute("SELECT student_name, school_name, snapshot_json, updated_at FROM student_cloud_profiles"):
        try:
            snapshot = json.loads(row["snapshot_json"] or "{}")
        except json.JSONDecodeError:
            snapshot = {}
        profiles[str(row["student_name"]).strip()].append((row, snapshot))
    return profiles


def course_summary(person, profiles):
    candidates = []
    for row, snapshot in profiles.get(person["name"], []):
        courses = ((snapshot.get("progress") or {}).get("courses") or {})
        for key, course in courses.items():
            path = str(course.get("markdown_path") or "")
            if "逐集个人作业" not in str(key) and "逐集个人作业" not in path:
                continue
            items = [v for v in (course.get("items") or {}).values() if isinstance(v, dict) and v.get("active") is not False]
            watched = sum(is_watched(item) for item in items)
            filled = sum(str(item.get("homework_status") or "") == "completed" for item in items)
            started = sum(to_float((item.get("watch_summary") or {}).get("effective_watch_seconds")) > 0 for item in items)
            last = max((item_time(item) for item in items), default="")
            candidates.append({"total": len(items), "watched": watched, "filled": filled, "started": started, "last": last, "profile_updated": row["updated_at"], "key": str(key)})
    matching = [course for course in candidates if person["id"] in course["key"]]
    pool = matching or candidates
    return max(pool, key=lambda c: (c["filled"], c["watched"], c["started"], c["profile_updated"] or ""), default=None)


def assessment(person, course):
    expected = person["expected"]
    if not course:
        return "尚未匹配到个人逐集MD云档案；请先在学生端确认导入的是本人作业，再点击“同步云端”。"
    watched, filled, total = course["watched"], course["filled"], course["total"]
    gap = max(expected - min(filled, expected), 0)
    ratio = filled / expected if expected else 0
    if filled >= expected and watched >= min(expected, total):
        return "个人逐集学习与填写已达到当前目标；后续只需确认正式提交和教师审核状态。"
    if filled == 0 and watched == 0:
        return f"云端已识别作业，但尚未形成有效观看和填写记录；建议从第1个未完成视频开始。"
    if watched > filled:
        return f"观看进度领先于填写，尚有{watched - filled}个已看视频未完成对应填写；建议先补齐这些内容。"
    if filled > watched:
        return f"填写记录多于达标观看{filled - watched}个，可能是观看时长尚未达标或进度未完全同步；请先同步并核对对应视频。"
    if ratio >= 0.8:
        return f"已进入收尾阶段，按填写目标还差{gap}个；建议优先完成差额后立即同步。"
    if ratio >= 0.3:
        return f"当前处于中段推进，按填写目标还差{gap}个；建议分批完成、每批后同步云端。"
    return f"当前处于起步阶段，按填写目标还差{gap}个；建议先连续完成一个小批次并确认云端已刷新。"


def format_time(value):
    if not value:
        return "暂无"
    return value.replace("T", " ")[:16]


def chunks(header, lines, limit=1750):
    result, current = [], header
    for line in lines:
        addition = "\n" + line
        if len(current) + len(addition) > limit and current != header:
            result.append(current)
            current = header + "\n" + line
        else:
            current += addition
    result.append(current)
    return result


def main():
    roster = parse_roster()
    profiles = load_profiles()
    captured = datetime.now().astimezone().strftime("%Y-%m-%d %H:%M")
    group_rows = defaultdict(list)
    for person in roster:
        course = course_summary(person, profiles)
        person["course"] = course
        person["assessment"] = assessment(person, course)
        group_rows[person["group"]].append(person)

    messages = []
    md = ["# StudyCheck 个人逐集云端进度深度分析", "", f"统计截止：{captured}（北京时间）", "", "口径：只统计《课程选择》79人的“个人逐集MD作业”云端记录；观看、填写、正式提交和教师确认是不同状态。", ""]
    for group in ("计算机学习小组", "电子学习小组"):
        people = group_rows[group]
        available = [p for p in people if p["course"]]
        watched = sum(p["course"]["watched"] for p in available)
        filled = sum(p["course"]["filled"] for p in available)
        expected = sum(p["expected"] for p in people)
        summary = f"【{group}｜个人逐集进度】\n统计截止：{captured}\n应统计{len(people)}人，{len(available)}人已匹配云档案，{len(people)-len(available)}人尚未同步。\n目标共{expected}个；云端达到观看要求{watched}个，已填写{filled}个。\n以下为逐人进度与行动建议："
        lines = []
        md += [f"## {group}", "", summary.replace("\n", "  \n"), ""]
        for p in people:
            c = p["course"]
            if c:
                progress = f"观看{c['watched']}/{p['expected']}，填写{c['filled']}/{p['expected']}，最后学习{format_time(c['last'] or c['profile_updated'])}"
                if c["total"] != p["expected"]:
                    progress += f"，云端版本共{c['total']}个（与目标数不一致，待核对导入MD）"
            else:
                progress = "尚未同步个人逐集作业"
            line = f"{p['name']}：{progress}。{p['assessment']}"
            lines.append(line)
            md += [f"- **{p['name']}（{p['school']}）**：{progress}。{p['assessment']}", ""]
        group_messages = chunks(summary, lines)
        total_parts = len(group_messages)
        for index, message in enumerate(group_messages, 1):
            messages.append(f"【{index}/{total_parts}】{message}\n\n说明：云端无记录不等于没有学习；已填写不等于教师已确认。")
    OUT_MD.parent.mkdir(parents=True, exist_ok=True)
    OUT_MD.write_text("\n".join(md), encoding="utf-8")
    OUT_JSON.write_text(json.dumps({"captured_at": captured, "messages": messages}, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({"report": str(OUT_MD), "message_file": str(OUT_JSON), "messages": len(messages), "groups": {g: len(v) for g, v in group_rows.items()}}, ensure_ascii=False))


if __name__ == "__main__":
    main()
