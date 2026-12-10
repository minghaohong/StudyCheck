"""平台内自动提醒（prof-batch2 第 6 项）——纯计算，不碰 Django、不走微信。

提醒名单每次现算，不写死 44 人名单：
- 谱系 baseline=0（baseline_count 口径：自报/云端/校准落到具体集的基线）
  或最后动态 >14 天；
- 排除洪铭浩、黄恩琪、冯思语、廖一涵、黄君御五人；
- 最后动态 = 提交/出分/心跳三者取最晚。

文案复用 2026-12-07 已起草的 44 条口径（教授清理核查文件第四节）：
开头带数据日期（今天 21:30 以前的数据），写明“这个结果已经发给老师了，
请和老师沟通”。只含本人情况，不带他人名字/分数。
"""

from __future__ import annotations

from datetime import date, datetime
from zoneinfo import ZoneInfo

from .course_lineage import summarize_student_lineage

EXCLUDED_NAMES = {"洪铭浩", "黄恩琪", "冯思语", "廖一涵", "黄君御"}
INACTIVITY_DAYS = 14
DISMISS_SUPPRESS_HOURS = 24

KIND_INACTIVE = "inactive"
KIND_NO_BASELINE = "no_baseline"

_SHANGHAI = ZoneInfo("Asia/Shanghai")


def _normalize_dt(value: datetime | None) -> datetime | None:
    """归一化为无时区的北京时间。

    生产 review_results 里 checked_at 带时区后缀（+08:00 与 +00:00 混用），
    updated_at/created_at 是无时区串；直接 max() 会抛
    "can't compare offset-naive and offset-aware datetimes"（2026-12-10
    生产提醒接口 500）。有时区的先转 Asia/Shanghai 再去 tzinfo——
    只 strip 会把 +00:00 的行读早 8 小时；无时区的按原样当北京时间。
    """
    if value is None or not isinstance(value, datetime):
        return value
    if value.tzinfo is None:
        return value
    return value.astimezone(_SHANGHAI).replace(tzinfo=None)


def _parse_dt(value) -> datetime | None:
    text = str(value or "").strip()
    if not text:
        return None
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%d"):
        try:
            return _normalize_dt(datetime.strptime(text, fmt))
        except ValueError:
            continue
    try:
        return _normalize_dt(datetime.fromisoformat(text))
    except ValueError:
        return None


def last_activity_for(student: dict, reviews: list[dict], heartbeat_by_student_id: dict[str, datetime]) -> datetime | None:
    """最后动态 = 提交/出分/心跳三者取最晚（与日报口径一致）。"""
    candidates: list[datetime] = []
    name = str(student.get("name") or "").strip()
    school = str(student.get("school") or "").strip()
    for row in reviews:
        if str(row.get("student_name") or "").strip() != name:
            continue
        if str(row.get("school_name") or "").strip() != school:
            continue
        for field in ("checked_at", "updated_at", "created_at"):
            parsed = _parse_dt(row.get(field))
            if parsed is not None:
                candidates.append(parsed)
    heartbeat = heartbeat_by_student_id.get(str(student.get("student_id") or ""))
    if heartbeat is not None:
        candidates.append(_normalize_dt(heartbeat))
    return max(candidates) if candidates else None


def build_message(*, name: str, target: int, remaining: int, days_inactive: int | None,
                  last_activity: datetime | None, kind: str, data_date: date) -> str:
    """按 12-07 模板拼一人一条提醒文案（只含本人情况）。"""
    head = f"今天 {data_date.isoformat()} 21:30 以前的数据：{name}同学，"
    last_text = last_activity.strftime("%Y-%m-%d") if last_activity else "无记录"
    if kind == KIND_NO_BASELINE and (days_inactive is None or days_inactive <= INACTIVITY_DAYS):
        body = (
            f"你的目标 {target} 集目前一集都还没完成，还剩 {remaining} 集，"
            f"最后动态是 {last_text}。"
        )
        tail = "这个结果已经发给老师了，请和老师沟通，尽快开始学习。"
    else:
        days = days_inactive if days_inactive is not None else 0
        if remaining >= target:
            body = (
                f"你已经 {days} 天没有学习动态了（最后动态 {last_text}），"
                f"目标 {target} 集一集都还没完成，还剩 {remaining} 集。"
            )
        else:
            body = (
                f"你已经 {days} 天没有学习动态了（最后动态 {last_text}），"
                f"目标 {target} 集还剩 {remaining} 集没学完。"
            )
        tail = "这个结果已经发给老师了，请和老师沟通，尽快恢复学习。"
    return head + body + tail


def compute_reminders(manifest_students: list[dict], reviews: list[dict],
                      heartbeat_by_student_id: dict[str, datetime],
                      data_date: date) -> list[dict]:
    """现算提醒名单。每条只含本人数据。

    返回每条：school/name/group/kind/days_inactive/last_activity/
    target/remaining/message。
    """
    reminders = []
    for student in manifest_students:
        name = str(student.get("name") or "").strip()
        if not name or name in EXCLUDED_NAMES:
            continue
        summary = summarize_student_lineage(
            student, {"progress": {"courses": {}}}, reviews)
        baseline = summary["student_report_or_cloud_baseline_count"]
        remaining = summary["remaining_video_count"]
        target = summary["target_video_count"]
        last = last_activity_for(student, reviews, heartbeat_by_student_id)
        days_inactive = (data_date - last.date()).days if last is not None else None
        kind = None
        if baseline == 0:
            kind = KIND_NO_BASELINE
        if days_inactive is not None and days_inactive > INACTIVITY_DAYS:
            kind = KIND_INACTIVE
        if kind is None:
            continue
        reminders.append({
            "school": str(student.get("school") or "").strip(),
            "name": name,
            "group": str(student.get("group") or "").strip(),
            "kind": kind,
            "days_inactive": days_inactive,
            "last_activity": last.strftime("%Y-%m-%d %H:%M:%S") if last else None,
            "target": target,
            "remaining": remaining,
            "message": build_message(
                name=name, target=target, remaining=remaining,
                days_inactive=days_inactive, last_activity=last,
                kind=kind, data_date=data_date),
        })
    reminders.sort(key=lambda item: (-(item["days_inactive"] or 0), item["name"]))
    return reminders
