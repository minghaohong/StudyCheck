# -*- coding: utf-8 -*-
"""学生端学习复盘中心（v0.7.1 · P2）。

四个只读聚合，回答学生「我到底哪里不会、最近有没有变好」：

- :func:`wrong_book`   错题本 —— 把评审结果里的每一条 issue 拆成一条独立记录
- :func:`weak_points`  薄弱点 —— 同一类问题反复出现的，聚合起来看趋势
- :func:`calendar`     学习日历 —— 按天汇总学习时长、提交次数、通过情况
- :func:`score_trend`  成绩趋势 —— 按时间顺序的分数曲线，含移动平均与环比

三条共同约定：

1. **只读**。这四个接口都不写服务端任何表，只有 v0.7.2 新增的「已掌握」
   标记会落到 ``dashboard_masteredissue`` 一张表（见 :func:`set_mastered`），
   其余数据一律只在客户端本地保存，换机时随学习档案一起走（与
   ``/api/v1/profile/*`` 的服务端只读原则一致）。
2. **同一口径**。同一次作业、同一个学习日只取最新一条记录，与教师提交列表、
   数据看板的 latest-record 规则完全一致，避免同一份作业改两次被算两遍。
3. **失败不炸**。库里缺表、字段缺失、时间格式不对，一律退化成空结果并带上
   ``data_error`` 说明，不向学生抛 500 —— 复盘数据算不出来，不该拦住他交作业。
"""

from __future__ import annotations

import json
import re
import sqlite3
from collections import defaultdict
from contextlib import closing
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Iterable

# 趋势窗口：用「最近 14 天 vs 之前 14 天」判断某个薄弱点在变好还是变差。
TREND_WINDOW_DAYS = 14
# 错题本默认只回最近 N 条，避免一次把整学期数据推给客户端。
WRONG_BOOK_LIMIT = 300
# 薄弱点最多展示 N 类，按出现次数排序。
WEAK_POINT_LIMIT = 12

SEVERITY_LABELS = {"high": "高频错误", "medium": "需要注意", "low": "轻微问题"}
_SEVERITY_RANK = {"high": 0, "medium": 1, "low": 2}
SEVERITY_HIGH_KEYS = ("error", "fail", "critical", "high", "block", "严重", "错误", "未通过")
SEVERITY_LOW_KEYS = ("info", "low", "hint", "tip", "提示", "建议")

_WHITESPACE = re.compile(r"[\s\u3000]+")
_TRAILING_PUNCT = re.compile(r"[。．.，,；;：:！!？?、]+$")


# ---------------------------------------------------------------------------
# 基础工具：读连接、表探测、时间解析
# ---------------------------------------------------------------------------


def _read_only(db_path: Path | str | None) -> sqlite3.Connection | None:
    """以只读方式打开 sqlite；路径不存在就返回 None（而不是抛异常）。"""
    if not db_path:
        return None
    path = Path(db_path)
    if not path.is_file():
        return None
    try:
        uri = f"{path.resolve().as_uri()}?mode=ro"
        connection = sqlite3.connect(uri, uri=True, timeout=1.0)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA query_only = ON")
        return connection
    except sqlite3.Error:
        return None


def _table_exists(connection: sqlite3.Connection | None, name: str) -> bool:
    if connection is None:
        return False
    try:
        return connection.execute(
            "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?", (name,)
        ).fetchone() is not None
    except sqlite3.Error:
        return False


def _columns(connection: sqlite3.Connection | None, table: str) -> set[str]:
    if connection is None:
        return set()
    try:
        return {str(row["name"]) for row in connection.execute(f"PRAGMA table_info({table})")}
    except sqlite3.Error:
        return set()


def _loads(value: Any, default: Any) -> Any:
    if isinstance(value, (list, dict)):
        return value
    try:
        return json.loads(str(value or ""))
    except (TypeError, ValueError, json.JSONDecodeError):
        return default


def _parse_ts(value: Any) -> datetime | None:
    """把任意时间表示解析成 naive UTC；解析不了返回 None。

    统一归一成 UTC 是有意的：库里既有 ``+08:00`` 的本地时间，也有 ``Z`` 结尾的
    服务端时间，直接比较字符串会把同一时刻判成两个时间点。
    """
    text = str(value or "").strip()
    if not text:
        return None
    try:
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is not None:
        parsed = parsed.astimezone(timezone.utc).replace(tzinfo=None)
    return parsed


def _as_date(value: Any) -> date | None:
    parsed = _parse_ts(value)
    return parsed.date() if parsed else None


def _clean(text: Any) -> str:
    return _WHITESPACE.sub(" ", str(text or "")).strip()


def _topic_key(text: Any) -> str:
    """归类用的键：去掉空白与句末标点，大小写归一。

    只用于「这是不是同一类问题」的判断，展示时仍然用原文。
    """
    normalized = _WHITESPACE.sub("", str(text or ""))
    return _TRAILING_PUNCT.sub("", normalized).lower()


def _severity(level: Any) -> str:
    text = str(level or "").strip().lower()
    if any(key in text for key in SEVERITY_HIGH_KEYS):
        return "high"
    if any(key in text for key in SEVERITY_LOW_KEYS):
        return "low"
    return "medium"


def _percent(score: Any, max_score: Any) -> float:
    try:
        numerator = float(score or 0)
        denominator = float(max_score or 0)
    except (TypeError, ValueError):
        return 0.0
    if denominator <= 0:
        return 0.0
    return round(100.0 * numerator / denominator, 1)


def _scope_sql(student_id: str, school_name: str, student_name: str) -> tuple[str, list[Any]]:
    """学生范围条件。

    优先用 ``student_id``（稳定），退化到「学校 + 姓名」（老数据只有姓名）。
    两者都没有就返回一个恒假条件，宁可空结果也不要串号。
    """
    student_id = _clean(student_id)
    school_name = _clean(school_name)
    student_name = _clean(student_name)
    if student_id and school_name and student_name:
        # 学校已经明确时，student_id 也必须受学校约束。历史版本常把纯姓名写进
        # student_id；若继续使用 ``student_id = ? OR ...``，两所学校的同名学生会
        # 在错题本、趋势与档案恢复中互相看到数据。
        return (
            "((student_id = ? AND school_name = ?) OR (school_name = ? AND student_name = ?))",
            [student_id, school_name, school_name, student_name],
        )
    if student_id:
        return "student_id = ?", [student_id]
    if school_name and student_name:
        return "(school_name = ? AND student_name = ?)", [school_name, student_name]
    return "1 = 0", []


# ---------------------------------------------------------------------------
# 记录装载：latest-record 去重
# ---------------------------------------------------------------------------


def _latest_records(
    connection: sqlite3.Connection,
    *,
    student_id: str = "",
    school_name: str = "",
    student_name: str = "",
) -> tuple[list[dict[str, Any]], str]:
    """取该学生每个（作业, 学习日）组合的最新一条评审记录。

    返回 ``(records, data_error)``。``records`` 按时间正序，方便直接画曲线。
    """
    if not _table_exists(connection, "review_results"):
        return [], "评审数据暂时不可用（缺少 review_results 表），以下内容可能不完整。"
    columns = _columns(connection, "review_results")
    required = {"id", "school_name", "student_name", "assignment_key", "learning_day_key", "issues_json"}
    missing = required - columns
    if missing:
        return [], f"评审数据结构不完整（缺少 {', '.join(sorted(missing))}），以下内容可能不完整。"

    where_sql, params = _scope_sql(student_id, school_name, student_name)
    select_columns = [
        "id",
        "school_name",
        "student_name",
        "assignment_key",
        "assignment_name" if "assignment_name" in columns else "'' AS assignment_name",
        "learning_day_key",
        "learning_day_label" if "learning_day_label" in columns else "'' AS learning_day_label",
        "checked_at" if "checked_at" in columns else "'' AS checked_at",
        "score" if "score" in columns else "0 AS score",
        "max_score" if "max_score" in columns else "0 AS max_score",
        "status" if "status" in columns else "'' AS status",
        "summary" if "summary" in columns else "'' AS summary",
        "issues_json",
        "updated_at" if "updated_at" in columns else "'' AS updated_at",
    ]
    try:
        rows = connection.execute(
            f"SELECT {', '.join(select_columns)} FROM review_results WHERE {where_sql} "
            "ORDER BY id",
            params,
        ).fetchall()
    except sqlite3.Error:
        return [], "评审数据读取失败，以下内容可能不完整。"

    # 同一（作业, 学习日）保留 updated_at 最新、其次 id 最大的一条。
    best: dict[tuple[str, str], dict[str, Any]] = {}
    for row in rows:
        item = {key: row[key] for key in row.keys()}
        key = (str(item.get("assignment_key") or ""), str(item.get("learning_day_key") or ""))
        current = best.get(key)
        if current is None or _is_newer(item, current):
            best[key] = item

    records = sorted(best.values(), key=lambda item: (_sort_stamp(item), int(item.get("id") or 0)))
    return records, ""


def _sort_stamp(item: dict[str, Any]) -> str:
    for field in ("checked_at", "updated_at"):
        parsed = _parse_ts(item.get(field))
        if parsed is not None:
            return parsed.isoformat()
    return ""


def _is_newer(candidate: dict[str, Any], incumbent: dict[str, Any]) -> bool:
    left = _parse_ts(candidate.get("updated_at")) or _parse_ts(candidate.get("checked_at"))
    right = _parse_ts(incumbent.get("updated_at")) or _parse_ts(incumbent.get("checked_at"))
    if left is not None and right is not None and left != right:
        return left > right
    return int(candidate.get("id") or 0) > int(incumbent.get("id") or 0)


def _issues_of(item: dict[str, Any]) -> list[dict[str, str]]:
    """把一条记录的 issues_json 摊平成 [{level, message, location, topic, severity}]。"""
    raw = _loads(item.get("issues_json"), [])
    if not isinstance(raw, list):
        return []
    result: list[dict[str, str]] = []
    for entry in raw:
        if isinstance(entry, dict):
            message = _clean(entry.get("message") or entry.get("title") or entry.get("code"))
            location = _clean(entry.get("location") or entry.get("section") or "")
            level = _clean(entry.get("level"))
        else:
            message = _clean(entry)
            location = ""
            level = ""
        if not message and not location:
            continue
        # 没有 message 时用 location 兜底，否则这一类问题会全部归到空主题。
        # 主题去掉句末标点，保证「标点符号错误。」和「标点符号错误」在界面上
        # 显示成同一个主题（message 本身不改，保留评语原话）。
        raw_topic = message or location
        topic_text = _TRAILING_PUNCT.sub("", raw_topic) or raw_topic
        result.append({
            "level": level,
            "message": message,
            "location": location,
            "topic": topic_text,
            "topic_key": _topic_key(topic_text),
            "severity": _severity(level),
        })
    return result


def _learning_scope(
    columns: set[str],
    student_id: str,
    school_name: str,
    student_name: str,
) -> tuple[str, list[Any]]:
    """learning_sessions 的范围条件——按这张表实际有哪些列来决定。

    这张表在不同版本里建过不同形态（有的只有 student_id），所以不能直接套用
    review_results 的条件，否则会拼出引用不存在列的 SQL。
    """
    if student_id and "student_id" in columns:
        return "student_id = ?", [_clean(student_id)]
    if school_name and student_name and {"school_name", "student_name"} <= columns:
        return "(school_name = ? AND student_name = ?)", [_clean(school_name), _clean(student_name)]
    return "1 = 0", []


def _record_label(item: dict[str, Any]) -> str:
    return (
        _clean(item.get("learning_day_label"))
        or _clean(item.get("learning_day_key"))
        or _clean(item.get("assignment_name"))
        or "未标注学习日"
    )


def _record_date(item: dict[str, Any]) -> date | None:
    for field in ("checked_at", "updated_at"):
        value = _as_date(item.get(field))
        if value is not None:
            return value
    return None


# ---------------------------------------------------------------------------
# 1. 错题本
# ---------------------------------------------------------------------------


def _suggestion(topic: str, count: int) -> str:
    if count >= 3:
        return f"「{topic}」已经出现 {count} 次，属于顽固问题：先照老师评语原话改一次，再找 2 道同类题单独练。"
    if count == 2:
        return f"「{topic}」出现过 2 次，下次提交前对着这一条逐项自查一遍。"
    return f"「{topic}」只出现过 1 次，确认一下是偶发笔误还是真的没懂。"


def wrong_book(
    *,
    review_db: Path | str | None,
    django_db: Path | str | None = None,
    student_id: str = "",
    school_name: str = "",
    student_name: str = "",
    limit: int = WRONG_BOOK_LIMIT,
) -> dict[str, Any]:
    """错题本：把每条 issue 拆成一条可勾选的「错在哪」。

    v0.7.2 起每条带 ``mastered``（服务端已掌握标记）。``django_db`` 不传或
    表读不到时，``mastered_available=False``、每条 ``mastered=False``，
    前端据此退回本地 localStorage 标记，行为与 v0.7.1 一致。
    """
    connection = _read_only(review_db)
    if connection is None:
        return {
            "items": [],
            "topics": [],
            "mastered_available": False,
            "counts": {"items": 0, "topics": 0, "assignments": 0, "repeat": 0, "mastered": 0},
            "data_error": "评审数据暂时不可用（数据库未就绪），以下内容可能不完整。",
        }
    try:
        records, data_error = _latest_records(
            connection, student_id=student_id, school_name=school_name, student_name=student_name
        )
    finally:
        connection.close()

    # 先统计「同一类问题出现过几次」，再回填到每一条上
    topic_counts: dict[str, int] = defaultdict(int)
    for record in records:
        for issue in _issues_of(record):
            topic_counts[issue["topic_key"]] += 1

    items: list[dict[str, Any]] = []
    for record in records:
        record_date = _record_date(record)
        for index, issue in enumerate(_issues_of(record)):
            appearances = topic_counts.get(issue["topic_key"], 1)
            items.append({
                "id": f"{record.get('id')}:{index}",
                "record_id": int(record.get("id") or 0),
                "assignment_key": _clean(record.get("assignment_key")),
                "assignment_name": _clean(record.get("assignment_name")) or "未命名作业",
                "learning_day_key": _clean(record.get("learning_day_key")),
                "learning_day_label": _record_label(record),
                "date": record_date.isoformat() if record_date else "",
                "level": issue["level"],
                "severity": issue["severity"],
                "severity_label": SEVERITY_LABELS.get(issue["severity"], ""),
                "message": issue["message"],
                "location": issue["location"],
                "topic": issue["topic"],
                "topic_key": issue["topic_key"],
                "appearances": appearances,
                "is_repeat": appearances > 1,
                "status": _clean(record.get("status")),
                "score": record.get("score") or 0,
                "max_score": record.get("max_score") or 0,
                "percent": _percent(record.get("score"), record.get("max_score")),
                "suggestion": _suggestion(issue["topic"], appearances),
            })

    # v0.7.2：「已掌握」标记。读不到这张表不算错题本出错，只是退回本地标记。
    mastered_set, mastered_available = (
        mastered_keys(django_db, student_id=student_id, school_name=school_name, student_name=student_name)
        if django_db else (set(), False)
    )
    for entry in items:
        entry["mastered"] = (entry["assignment_key"], entry["topic_key"]) in mastered_set

    # 最近发生的排在前面；同一时间按严重程度排
    items.sort(
        key=lambda entry: (entry["date"], -_SEVERITY_RANK.get(entry["severity"], 3)),
        reverse=True,
    )

    grouped: dict[str, dict[str, Any]] = {}
    for entry in items:
        key = _topic_key(entry["topic"])
        bucket = grouped.setdefault(key, {
            "topic": entry["topic"],
            "count": 0,
            "last_seen": "",
            "assignments": [],
            "severity": entry["severity"],
        })
        bucket["count"] += 1
        bucket["last_seen"] = max(bucket["last_seen"], entry["date"])
        if entry["assignment_name"] not in bucket["assignments"]:
            bucket["assignments"].append(entry["assignment_name"])
        if _SEVERITY_RANK.get(entry["severity"], 3) < _SEVERITY_RANK.get(bucket["severity"], 3):
            bucket["severity"] = entry["severity"]

    topics = sorted(grouped.values(), key=lambda entry: (-entry["count"], entry["topic"]))[:WEAK_POINT_LIMIT]
    for entry in topics:
        entry["suggestion"] = _suggestion(entry["topic"], entry["count"])
        entry["assignment_count"] = len(entry["assignments"])
        entry["assignments"] = entry["assignments"][:5]

    limited = items[: max(1, int(limit or WRONG_BOOK_LIMIT))]
    return {
        "items": limited,
        "topics": topics,
        "mastered_available": mastered_available,
        "counts": {
            "items": len(items),
            "shown": len(limited),
            "topics": len(grouped),
            "assignments": len({entry["assignment_name"] for entry in items}),
            "repeat": len([entry for entry in items if entry["is_repeat"]]),
            "mastered": len([entry for entry in items if entry["mastered"]]),
        },
        "data_error": data_error,
    }


# ---------------------------------------------------------------------------
# 1.5 「已掌握」标记（v0.7.2）
# ---------------------------------------------------------------------------
#
# v0.7.1 的这个标记只写浏览器 localStorage，换机 / 清缓存 / 重装就全丢。
# v0.7.2 把它落到 Django 侧 ``dashboard_masteredissue``：
#
# - 键与学生端错题本完全同一套算法：``_topic_key()`` 归一后的 ``issue_key``，
#   加 ``assignment_key`` 一起决定「哪一条错题」；
# - 唯一约束 ``(student_ref, assignment_key, issue_key)`` 保证幂等；
# - 这是全服务「只读」原则的唯一例外：只增删本表，绝不碰成绩 / 评审 / 提交。

MASTERED_TABLE = "dashboard_masteredissue"


def _write_connection(db_path: Path | str | None) -> sqlite3.Connection | None:
    """以可写方式打开 sqlite；文件不存在就返回 None（绝不新建空库）。

    只给「已掌握」标记用。库里任何别的写操作都不要走这里。
    """
    if not db_path:
        return None
    path = Path(db_path)
    if not path.is_file():
        return None
    try:
        connection = sqlite3.connect(path, timeout=1.0)
        connection.row_factory = sqlite3.Row
        return connection
    except sqlite3.Error:
        return None


def _mastered_ref(student_id: str, school_name: str, student_name: str) -> str:
    """学生标识与 ``student_id`` 同口径；没有 student_id 时用「姓名@学校」兜底。"""
    student_id = _clean(student_id)
    if student_id:
        return student_id
    school_name = _clean(school_name)
    student_name = _clean(student_name)
    if school_name and student_name:
        return f"{student_name}@{school_name}"
    return ""


def _mastered_scope(
    student_ref: str, school_name: str, student_name: str
) -> tuple[str, list[Any]]:
    """已掌握标记的学生范围条件，口径与 ``_scope_sql`` 一致。"""
    student_ref = _clean(student_ref)
    school_name = _clean(school_name)
    student_name = _clean(student_name)
    if student_ref and school_name and student_name:
        return "(student_ref = ? OR (school_name = ? AND student_name = ?))", [
            student_ref, school_name, student_name,
        ]
    if student_ref:
        return "student_ref = ?", [student_ref]
    if school_name and student_name:
        return "(school_name = ? AND student_name = ?)", [school_name, student_name]
    return "1 = 0", []


def mastered_keys(
    django_db: Path | str | None,
    *,
    student_id: str = "",
    school_name: str = "",
    student_name: str = "",
) -> tuple[set[tuple[str, str]], bool]:
    """读出该学生所有已掌握的 ``(assignment_key, issue_key)``。

    返回 ``(keys, available)``：``available=False`` 表示这张表读不到
    （缺表 / 库不存在 / 库损坏）。调用方据此决定要不要退回本地标记，
    而不是把「读不到」当成「全都没掌握」。
    """
    student_ref = _mastered_ref(student_id, school_name, student_name)
    where_sql, params = _mastered_scope(student_ref, school_name, student_name)
    if where_sql == "1 = 0":
        # 没有身份时谈不上「有标记」，但不属于读不到，不触发降级提示。
        return set(), True
    connection = _read_only(django_db)
    if connection is None:
        return set(), False
    try:
        if not _table_exists(connection, MASTERED_TABLE):
            return set(), False
        rows = connection.execute(
            f"SELECT assignment_key, issue_key FROM {MASTERED_TABLE} WHERE {where_sql}",
            params,
        ).fetchall()
    except sqlite3.Error:
        return set(), False
    finally:
        connection.close()
    return {
        (_clean(row["assignment_key"]), _clean(row["issue_key"]))
        for row in rows
        if _clean(row["issue_key"])
    }, True


def set_mastered(
    django_db: Path | str | None,
    *,
    student_id: str = "",
    school_name: str = "",
    student_name: str = "",
    assignment_key: str = "",
    issue_key: str = "",
    issue_message: str = "",
    mastered: bool = True,
) -> dict[str, Any]:
    """写入 / 撤销一条「已掌握」标记。

    ``mastered=True`` 走 ``INSERT ... ON CONFLICT DO UPDATE``（幂等）；
    ``mastered=False`` 删掉该行 —— 学生取消勾选就该真的消失，不留墓碑。

    返回 ``{ok, mastered, issue_key, reason, error}``，任何失败都只回结构化
    原因，不抛异常：标记失败不该让整个错题本用不了。
    """
    result: dict[str, Any] = {
        "ok": False,
        "mastered": bool(mastered),
        "issue_key": "",
        "reason": "",
        "error": "",
    }
    student_ref = _mastered_ref(student_id, school_name, student_name)
    assignment_key = _clean(assignment_key)
    # 前端拿到的 topic_key 可能因版本差异没有下发，退化成用原文再归一一次，
    # 保证服务端算出来的键和错题本条目上的键永远同一套算法。
    normalized = _clean(issue_key) or _topic_key(issue_message)
    normalized = _topic_key(normalized)
    result["issue_key"] = normalized

    if not student_ref:
        result["reason"] = "no_identity"
        return result
    if not assignment_key:
        result["reason"] = "no_assignment"
        return result
    if not normalized:
        result["reason"] = "no_issue_key"
        return result
    if not django_db:
        result["reason"] = "no_db"
        return result

    connection = _write_connection(django_db)
    if connection is None:
        result["reason"] = "db_unavailable"
        return result
    try:
        if not _table_exists(connection, MASTERED_TABLE):
            result["reason"] = "table_missing"
            return result
        if mastered:
            connection.execute(
                f"""
                INSERT INTO {MASTERED_TABLE} (
                    student_ref, school_name, student_name, assignment_key,
                    issue_key, issue_message, mastered_at, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT (student_ref, assignment_key, issue_key) DO UPDATE SET
                    issue_message = excluded.issue_message,
                    mastered_at = excluded.mastered_at
                """,
                (
                    student_ref,
                    _clean(school_name),
                    _clean(student_name),
                    assignment_key,
                    normalized,
                    str(issue_message or ""),
                    datetime.now(timezone.utc).isoformat(),
                    datetime.now(timezone.utc).isoformat(),
                ),
            )
        else:
            connection.execute(
                f"DELETE FROM {MASTERED_TABLE} "
                "WHERE student_ref = ? AND assignment_key = ? AND issue_key = ?",
                (student_ref, assignment_key, normalized),
            )
        connection.commit()
    except sqlite3.Error as exc:
        # 库只读 / 表被锁 / 结构不对，都收敛成同一个可读原因。
        result["reason"] = "db_readonly" if "readonly" in str(exc).lower() else "db_error"
        result["error"] = str(exc)
        return result
    finally:
        connection.close()

    result["ok"] = True
    return result


# ---------------------------------------------------------------------------
# 2. 薄弱点回顾
# ---------------------------------------------------------------------------


def weak_points(
    *,
    review_db: Path | str | None,
    student_id: str = "",
    school_name: str = "",
    student_name: str = "",
    window_days: int = TREND_WINDOW_DAYS,
) -> dict[str, Any]:
    """薄弱点回顾：同一类问题按时间窗分两段比较，判断在变好还是变差。

    参照点用「最近一条记录的时间」而不是「今天」，否则种子数据一放旧，
    所有薄弱点都会因为落在窗口外而被判成"已改善"。
    """
    connection = _read_only(review_db)
    if connection is None:
        return {
            "topics": [],
            "summary": {"topics": 0, "improving": 0, "worsening": 0, "steady": 0, "window_days": window_days},
            "data_error": "评审数据暂时不可用（数据库未就绪），以下内容可能不完整。",
        }
    try:
        records, data_error = _latest_records(
            connection, student_id=student_id, school_name=school_name, student_name=student_name
        )
    finally:
        connection.close()

    dated = [(record, _record_date(record)) for record in records]
    known = [moment for _, moment in dated if moment is not None]
    reference = max(known) if known else None
    window = max(1, int(window_days or TREND_WINDOW_DAYS))
    recent_floor = reference - timedelta(days=window - 1) if reference else None
    earlier_floor = reference - timedelta(days=2 * window - 1) if reference else None

    buckets: dict[str, dict[str, Any]] = {}
    for record, moment in dated:
        for issue in _issues_of(record):
            bucket = buckets.setdefault(issue["topic_key"], {
                "topic": issue["topic"],
                "count": 0,
                "recent": 0,
                "earlier": 0,
                "assignments": [],
                "first_seen": "",
                "last_seen": "",
                "severity": issue["severity"],
                "location": issue["location"],
            })
            bucket["count"] += 1
            if record.get("assignment_name") and _clean(record["assignment_name"]) not in bucket["assignments"]:
                bucket["assignments"].append(_clean(record["assignment_name"]))
            if moment is not None:
                stamp = moment.isoformat()
                bucket["first_seen"] = min(filter(None, [bucket["first_seen"], stamp]), default="")
                bucket["last_seen"] = max(bucket["last_seen"], stamp)
                if recent_floor is not None and moment >= recent_floor:
                    bucket["recent"] += 1
                elif earlier_floor is not None and earlier_floor <= moment < recent_floor:
                    bucket["earlier"] += 1
            if _SEVERITY_RANK.get(issue["severity"], 3) < _SEVERITY_RANK.get(bucket["severity"], 3):
                bucket["severity"] = issue["severity"]

    topics: list[dict[str, Any]] = []
    for bucket in buckets.values():
        if bucket["recent"] > bucket["earlier"]:
            trend, trend_label = "worsening", "最近更频繁了"
        elif bucket["recent"] < bucket["earlier"]:
            trend, trend_label = "improving", "最近好转了"
        else:
            trend, trend_label = "steady", "没有明显变化"
        topics.append({
            "topic": bucket["topic"],
            "count": bucket["count"],
            "recent_count": bucket["recent"],
            "earlier_count": bucket["earlier"],
            "trend": trend,
            "trend_label": trend_label,
            "assignments": bucket["assignments"][:6],
            "assignment_count": len(bucket["assignments"]),
            "first_seen": bucket["first_seen"],
            "last_seen": bucket["last_seen"],
            "severity": bucket["severity"],
            "severity_label": SEVERITY_LABELS.get(bucket["severity"], ""),
            "location": bucket["location"],
            "suggestion": _suggestion(bucket["topic"], bucket["count"]),
        })

    topics.sort(key=lambda entry: (-entry["count"], _SEVERITY_RANK.get(entry["severity"], 3), entry["topic"]))
    shown = topics[:WEAK_POINT_LIMIT]
    return {
        "topics": shown,
        "summary": {
            "topics": len(topics),
            "improving": len([entry for entry in topics if entry["trend"] == "improving"]),
            "worsening": len([entry for entry in topics if entry["trend"] == "worsening"]),
            "steady": len([entry for entry in topics if entry["trend"] == "steady"]),
            "window_days": window,
            "reference_date": reference.isoformat() if reference else "",
            "reviewed_records": len(records),
        },
        "data_error": data_error,
    }


# ---------------------------------------------------------------------------
# 3. 学习日历
# ---------------------------------------------------------------------------


def _month_bounds(month: str) -> tuple[date, date] | None:
    text = str(month or "").strip()
    if not re.fullmatch(r"\d{4}-\d{2}", text):
        return None
    try:
        start = date(int(text[:4]), int(text[5:7]), 1)
    except ValueError:
        return None
    end = date(start.year + 1, 1, 1) if start.month == 12 else date(start.year, start.month + 1, 1)
    return start, end


def calendar(
    *,
    review_db: Path | str | None,
    learning_db: Path | str | None = None,
    student_id: str = "",
    school_name: str = "",
    student_name: str = "",
    month: str = "",
) -> dict[str, Any]:
    """学习日历：按天汇总「学了多久、交了几次、过没过」。

    月份不传就取有数据的最新一个月（没有数据则取当月），这样客户端首屏
    不会因为学生上个月才学习而显示一片空白。
    """
    connection = _read_only(review_db)
    records: list[dict[str, Any]] = []
    data_error = ""
    if connection is None:
        data_error = "评审数据暂时不可用（数据库未就绪），以下内容可能不完整。"
    else:
        try:
            records, data_error = _latest_records(
                connection, student_id=student_id, school_name=school_name, student_name=student_name
            )
        finally:
            connection.close()

    day_bucket: dict[date, dict[str, Any]] = defaultdict(
        lambda: {"submissions": 0, "passed": 0, "scores": [], "assignments": []}
    )
    for record in records:
        moment = _record_date(record)
        if moment is None:
            continue
        bucket = day_bucket[moment]
        bucket["submissions"] += 1
        percent = _percent(record.get("score"), record.get("max_score"))
        bucket["scores"].append(percent)
        status = _clean(record.get("status")).lower()
        if any(key in status for key in ("passed", "approved", "通过")):
            bucket["passed"] += 1
        name = _clean(record.get("assignment_name"))
        if name and name not in bucket["assignments"]:
            bucket["assignments"].append(name)

    minutes_by_day: dict[date, float] = defaultdict(float)
    seconds_by_day: dict[date, float] = defaultdict(float)
    learning_connection = _read_only(learning_db)
    if learning_connection is not None:
        try:
            if _table_exists(learning_connection, "learning_sessions"):
                columns = _columns(learning_connection, "learning_sessions")
                stamp_column = (
                    "server_started_at" if "server_started_at" in columns
                    else "created_at" if "created_at" in columns else ""
                )
                seconds_column = (
                    "effective_seconds" if "effective_seconds" in columns
                    else "required_seconds" if "required_seconds" in columns else ""
                )
                where_sql, params = _learning_scope(columns, student_id, school_name, student_name)
                if stamp_column and seconds_column:
                    rows = learning_connection.execute(
                        f"SELECT {stamp_column} AS stamp, {seconds_column} AS seconds "
                        f"FROM learning_sessions WHERE {where_sql}",
                        params,
                    ).fetchall()
                    for row in rows:
                        moment = _as_date(row["stamp"])
                        if moment is None:
                            continue
                        try:
                            seconds = max(0.0, float(row["seconds"] or 0))
                        except (TypeError, ValueError):
                            seconds = 0.0
                        seconds_by_day[moment] += seconds
        except sqlite3.Error:
            pass
        finally:
            learning_connection.close()
    for moment, seconds in seconds_by_day.items():
        minutes_by_day[moment] = round(seconds / 60.0, 1)

    bounds = _month_bounds(month)
    if bounds is None:
        candidates = sorted(set(day_bucket) | set(minutes_by_day))
        if candidates:
            anchor = candidates[-1]
        else:
            anchor = date.today()
        bounds = _month_bounds(f"{anchor.year:04d}-{anchor.month:02d}")
    start, end = bounds

    days: list[dict[str, Any]] = []
    cursor = start
    while cursor < end:
        bucket = day_bucket.get(cursor)
        minutes = minutes_by_day.get(cursor, 0.0)
        scores = bucket["scores"] if bucket else []
        submissions = bucket["submissions"] if bucket else 0
        active = submissions > 0 or minutes > 0
        days.append({
            "date": cursor.isoformat(),
            "day": cursor.day,
            "weekday": cursor.weekday(),
            "minutes": round(minutes, 1),
            "submissions": submissions,
            "passed": bucket["passed"] if bucket else 0,
            "avg_score": round(sum(scores) / len(scores), 1) if scores else None,
            "assignments": (bucket["assignments"][:3] if bucket else []),
            "active": active,
            # 0–4 的热力等级，前端直接拿来上色，不用自己定阈值
            "level": _heat_level(minutes, submissions),
        })
        cursor += timedelta(days=1)

    active_days = [entry for entry in days if entry["active"]]
    all_days = sorted(set(day_bucket) | set(minutes_by_day))
    return {
        "month": f"{start.year:04d}-{start.month:02d}",
        "days": days,
        "summary": {
            "active_days": len(active_days),
            "total_minutes": round(sum(entry["minutes"] for entry in days), 1),
            "total_submissions": sum(entry["submissions"] for entry in days),
            "passed": sum(entry["passed"] for entry in days),
            "avg_score": _average([entry["avg_score"] for entry in active_days if entry["avg_score"] is not None]),
            "busiest_day": max(active_days, key=lambda entry: entry["minutes"])["date"] if active_days else "",
        },
        "streak": _streak(all_days),
        "data_error": data_error,
    }


def _heat_level(minutes: float, submissions: int) -> int:
    if minutes >= 60 or submissions >= 3:
        return 4
    if minutes >= 30 or submissions >= 2:
        return 3
    if minutes >= 10 or submissions >= 1:
        return 2
    if minutes > 0:
        return 1
    return 0


def _average(values: Iterable[float]) -> float | None:
    items = [float(value) for value in values if value is not None]
    if not items:
        return None
    return round(sum(items) / len(items), 1)


def _streak(days: list[date]) -> dict[str, Any]:
    """最长连续天数 + 从最近一天往前数的当前连续天数。"""
    if not days:
        return {"current": 0, "longest": 0, "last_active": ""}
    ordered = sorted(set(days))
    longest = 1
    run = 1
    for previous, current in zip(ordered, ordered[1:]):
        run = run + 1 if (current - previous).days == 1 else 1
        longest = max(longest, run)
    # 当前连续：从最后一天往前推
    current_run = 1
    for previous, current in zip(reversed(ordered), list(reversed(ordered))[1:]):
        if (previous - current).days == 1:
            current_run += 1
        else:
            break
    return {"current": current_run, "longest": longest, "last_active": ordered[-1].isoformat()}


# ---------------------------------------------------------------------------
# 4. 成绩趋势
# ---------------------------------------------------------------------------


def _teacher_scores(django_db: Path | str | None, *, school_name: str, student_name: str) -> dict[str, dict[str, Any]]:
    """从 Django 库取教师评分，按 assignment_key 建索引（取最新一条）。"""
    connection = _read_only(django_db)
    if connection is None:
        return {}
    try:
        if not _table_exists(connection, "dashboard_teacherfeedback"):
            return {}
        rows = connection.execute(
            "SELECT assignment_key, teacher_score, final_score, ai_weight_percent, decision, created_at "
            "FROM dashboard_teacherfeedback "
            "WHERE school_name = ? AND student_name = ? "
            "ORDER BY created_at DESC, id DESC",
            (_clean(school_name), _clean(student_name)),
        ).fetchall()
    except sqlite3.Error:
        return {}
    finally:
        connection.close()
    result: dict[str, dict[str, Any]] = {}
    for row in rows:
        key = _clean(row["assignment_key"])
        if not key or key in result:
            continue
        result[key] = {
            "teacher_score": row["teacher_score"],
            "final_score": row["final_score"],
            "ai_weight_percent": row["ai_weight_percent"],
            "decision": _clean(row["decision"]),
            "created_at": _clean(row["created_at"]),
        }
    return result


def _composite(ai_score: float | None, teacher_score: float | None, ai_weight: int) -> float | None:
    """与教师端 grading._composite 同语义：单边缺失取另一边，双边缺失才 None。"""
    if ai_score is None and teacher_score is None:
        return None
    if teacher_score is None:
        return ai_score
    if ai_score is None:
        return teacher_score
    try:
        weight = int(ai_weight if ai_weight is not None else 40)
    except (TypeError, ValueError):
        weight = 40
    weight = max(0, min(100, weight))
    return round((ai_score * weight + teacher_score * (100 - weight)) / 100.0, 1)


def score_trend(
    *,
    review_db: Path | str | None,
    django_db: Path | str | None = None,
    student_id: str = "",
    school_name: str = "",
    student_name: str = "",
    ma_window: int = 3,
) -> dict[str, Any]:
    """成绩趋势：自查/AI 分的时间曲线 + 教师分对照 + 移动平均 + 环比。"""
    connection = _read_only(review_db)
    if connection is None:
        return {
            "points": [],
            "moving_average": [],
            "summary": {"count": 0, "trend": "unknown", "trend_label": "暂无数据"},
            "data_error": "评审数据暂时不可用（数据库未就绪），以下内容可能不完整。",
        }
    try:
        records, data_error = _latest_records(
            connection, student_id=student_id, school_name=school_name, student_name=student_name
        )
    finally:
        connection.close()

    teacher = _teacher_scores(django_db, school_name=school_name, student_name=student_name)
    points: list[dict[str, Any]] = []
    for record in records:
        percent = _percent(record.get("score"), record.get("max_score"))
        key = _clean(record.get("assignment_key"))
        feedback = teacher.get(key) or {}
        teacher_score = feedback.get("teacher_score")
        weight = feedback.get("ai_weight_percent", 40)
        final_score = feedback.get("final_score")
        if final_score is None and teacher_score is not None:
            final_score = _composite(percent, float(teacher_score), weight or 40)
        points.append({
            "date": (_record_date(record) or date.min).isoformat() if _record_date(record) else "",
            "assignment_key": key,
            "assignment_name": _clean(record.get("assignment_name")) or "未命名作业",
            "learning_day_label": _record_label(record),
            "score": record.get("score") or 0,
            "max_score": record.get("max_score") or 0,
            "percent": percent,
            "ai_percent": percent,
            "teacher_percent": round(float(teacher_score), 1) if teacher_score is not None else None,
            "final_percent": round(float(final_score), 1) if final_score is not None else None,
            "status": _clean(record.get("status")),
            "decision": feedback.get("decision", ""),
        })

    window = max(1, int(ma_window or 3))
    moving: list[dict[str, Any]] = []
    for index, point in enumerate(points):
        start = max(0, index - window + 1)
        block = [entry["percent"] for entry in points[start:index + 1]]
        moving.append({"date": point["date"], "value": round(sum(block) / len(block), 1), "window": len(block)})

    percents = [point["percent"] for point in points]
    teachers = [point["teacher_percent"] for point in points if point["teacher_percent"] is not None]
    finals = [point["final_percent"] for point in points if point["final_percent"] is not None]
    first = percents[0] if percents else None
    last = percents[-1] if percents else None
    delta = round(last - first, 1) if first is not None and last is not None else None
    if delta is None:
        trend, trend_label = "unknown", "暂无数据"
    elif delta >= 5:
        trend, trend_label = "up", f"比第一次提交高了 {delta} 分"
    elif delta <= -5:
        trend, trend_label = "down", f"比第一次提交低了 {abs(delta)} 分"
    else:
        trend, trend_label = "flat", "整体持平"

    return {
        "points": points,
        "moving_average": moving,
        "summary": {
            "count": len(points),
            "first_percent": first,
            "last_percent": last,
            "delta": delta,
            "trend": trend,
            "trend_label": trend_label,
            "best_percent": max(percents) if percents else None,
            "worst_percent": min(percents) if percents else None,
            "average_percent": _average(percents),
            "average_teacher_percent": _average(teachers),
            "average_final_percent": _average(finals),
            "pass_rate": round(100.0 * len([value for value in percents if value >= 60]) / len(percents), 1) if percents else 0.0,
        },
        "data_error": data_error,
    }
