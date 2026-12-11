"""S4/A7：每天系统挑可疑 10 条抽查（教授 12-08 改口，替代 1785 条全复核）。

定稿规则（2026-12-11 S4，与接收端门禁、日报 caliber 同值）：
- 突发满分：同一学生 10 分钟内满分 >= 4 个（+5 分）。
- 0 观看出分：当天心跳增量严格 0 秒却出分（+4 分；日报展示口径的
  0.0h 不算，只拦严格 0 秒）。
- 短作答满分：单集作答 < 60 秒出满分（+4 分）。
- 分数被修改：归档历史里的旧分与当前分不同（+3 分）。
- 交后又改：同一评审行有归档历史（+2 分）。
- 满分本身 +1 分。
任务书口径（规则自动通过 + 10% 随机抽检）不采用：教授 12-08 已改口
为每天系统挑可疑 10 条，以教授最新口径为准。输入是 dict 行，不读库、
不写库；排序全确定（分数字段、学生、时间、作业），不用随机种子；
若当天可疑不足 10 条，剩余名额按分数从高到低补齐，仍取满 10 条。
"""
from datetime import datetime, timedelta

BURST_N = 4
BURST_MINUTES = 10
MIN_ANSWER_SECONDS = 60
DEFAULT_LIMIT = 10


def _parse_dt(value):
    if not value:
        return None
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None


def _is_full(row):
    score = row.get("score")
    max_score = row.get("max_score")
    return score is not None and max_score and score == max_score


def pick_daily_suspicious(records, day, limit=DEFAULT_LIMIT):
    """挑当日可疑评审行（每行 dict：student, checked_at, score, max_score,
    assignment；可选 hb_delta_sec, answer_seconds, history_count, prev_score）。
    返回按可疑程度排好的行（每行多 suspicious_points / suspicious_reasons）。
    """
    rows = [dict(r) for r in records]
    full_by_student = {}
    for row in rows:
        if _is_full(row):
            full_by_student.setdefault(str(row.get("student") or ""), []).append(row)
    burst_info = {}
    for student, student_rows in full_by_student.items():
        times = sorted(
            t for t in (_parse_dt(r.get("checked_at")) for r in student_rows) if t is not None
        )
        best = 0
        window = None
        for i, start in enumerate(times):
            j = i
            while j < len(times) and (times[j] - start) <= timedelta(minutes=BURST_MINUTES):
                j += 1
            if j - i > best:
                best = j - i
                window = (times[i], times[j - 1])
        if best >= BURST_N:
            burst_info[student] = (best, window)
    scored = []
    for row in rows:
        points = 0
        reasons = []
        student = str(row.get("student") or "")
        if student in burst_info:
            best, window = burst_info[student]
            points += 5
            row["suspicious_burst_span"] = (window[1] - window[0]).total_seconds()
            reasons.append("%s-%s 内满分 %d 个" % (
                window[0].strftime("%H:%M"), window[1].strftime("%H:%M"), best))
        hb = row.get("hb_delta_sec")
        if _is_full(row) and hb is not None and float(hb) == 0.0:
            points += 4
            reasons.append("当天心跳增量严格 0 秒却出分")
        answer_seconds = row.get("answer_seconds")
        if _is_full(row) and answer_seconds is not None and float(answer_seconds) < MIN_ANSWER_SECONDS:
            points += 4
            reasons.append("单集作答 %s 秒出满分" % answer_seconds)
        prev = row.get("prev_score")
        if prev is not None and row.get("score") is not None and float(prev) != float(row["score"]):
            points += 3
            reasons.append("分数被修改（%s -> %s）" % (prev, row["score"]))
        if int(row.get("history_count") or 0) > 0:
            points += 2
            reasons.append("交后又改（有 %d 条归档历史）" % int(row["history_count"]))
        if _is_full(row):
            points += 1
        scored.append((points, reasons, row))
    scored.sort(key=lambda item: (
        -item[0],
        item[2].get("suspicious_burst_span") if item[2].get("suspicious_burst_span") is not None else 10 ** 9,
        str(item[2].get("student") or ""),
        str(item[2].get("checked_at") or ""),
        str(item[2].get("assignment") or ""),
    ))
    out = []
    for points, reasons, row in scored[: int(limit)]:
        row = dict(row)
        row["suspicious_points"] = points
        row["suspicious_reasons"] = reasons
        out.append(row)
    return out
