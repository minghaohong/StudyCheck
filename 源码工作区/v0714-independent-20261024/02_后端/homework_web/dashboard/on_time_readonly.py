# -*- coding: utf-8 -*-
"""按时率只读聚合层（2026-11-23 21:30 口径）。

三份真实数据源，全部以只读方式打开，不写库、不造数据、不缓存推断值：

1. ``answer_window_requests``（与 review_results 同库）
   —— 已批准且已领取的 grant 窗口 ``grant_started_at → grant_expires_at`` 才是延期；
      不再使用 analytics_source 的 ``extension_due_at``（现为占位 None）。
2. ``personal_episode_lineage.json``
   —— 必看视频清单取 ``students[*].episodes``；生产库 ``required_videos`` 全空，不用它。
      视频时长取谱系 episode 的 ``duration_seconds``/``video_duration_seconds``/``duration``，
      **不用** learning_sessions.required_seconds（可能为 0，且它是作答窗口不是片长）。
3. ``learning_sessions.db``
   —— 有效秒数取 ``learning_sessions.effective_seconds``；
      播放位置取 ``learning_heartbeats.position_seconds``，只认 ``accepted=1``。

跨库关联：学生按姓名（school 可选）；作业按标题（review_results.assignment_name）。
**禁止用 assignment_key 直连**。同名不同校/不同身份一律标记 ``needs_manual_match``，
不静默合并、不任选一条。
"""

from __future__ import annotations

import json
import sqlite3
from collections import defaultdict
from collections.abc import Mapping
from datetime import datetime, timezone as dt_timezone
from pathlib import Path
from typing import Any

# ---------------------------------------------------------------------------
# M4 endpoint-layer imports (added 2026-12-04, X12 reconciliation).
# The Feng aggregation layer above does not depend on Django; the M4 code
# below (build_insights) does. review_repository's read-only connection is
# imported as _review_store_connection so it never collides with this
# module's Feng _readonly_connection() sqlite helper.
# ---------------------------------------------------------------------------
import hashlib

from django.conf import settings

from accounts.models import Profile
from .course_lineage import episode_key
from .models import Assignment
from .review_repository import ReviewDataError, _readonly_connection as _review_store_connection


_UTC = dt_timezone.utc

# 谱系里视频时长的候选字段（按优先级）；learning_sessions.required_seconds 明确不在其中。
_DURATION_KEYS = ("duration_seconds", "video_duration_seconds", "duration")


def _readonly_connection(path: str | Path) -> sqlite3.Connection | None:
    """以 URI 只读模式打开；文件不存在返回 None，绝不创建或写入。"""
    target = Path(path)
    if not target.is_file():
        return None
    conn = sqlite3.connect(f"file:{target.as_posix()}?mode=ro", uri=True, timeout=5)
    conn.row_factory = sqlite3.Row
    return conn


def _as_datetime(value: Any) -> datetime | None:
    """把 epoch 实数 / ISO 字符串 / datetime 统一成 UTC aware datetime。"""
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, datetime):
        return value.replace(tzinfo=_UTC) if value.tzinfo is None else value.astimezone(_UTC)
    if isinstance(value, (int, float)):
        number = float(value)
    elif isinstance(value, str):
        text = value.strip()
        if not text:
            return None
        try:
            number = float(text)
        except ValueError:
            try:
                parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
            except ValueError:
                return None
            return parsed.replace(tzinfo=_UTC) if parsed.tzinfo is None else parsed.astimezone(_UTC)
    else:
        return None
    if number <= 0 or number != number or number in (float("inf"), float("-inf")):
        return None
    try:
        return datetime.fromtimestamp(number, tz=_UTC)
    except (OverflowError, OSError, ValueError):
        return None


def _named_rows(conn: sqlite3.Connection | None, sql: str, params: tuple[Any, ...]) -> list[dict[str, Any]]:
    if conn is None:
        return []
    try:
        return [dict(row) for row in conn.execute(sql, params).fetchall()]
    except sqlite3.Error:
        return []


def mark_name_collisions(rows: list[Mapping[str, Any]]) -> tuple[list[dict[str, Any]], bool]:
    """按姓名找同名撞车：同名对应多个学校或身份即标记，不合并。

    返回 ``(collisions, needs_manual_match)``。调用方遇到 needs_manual_match
    必须转人工核对，不能任选一条继续算按时率。
    """
    by_name: dict[str, dict[str, Any]] = {}
    for row in rows:
        name = str(row.get("student_name") or row.get("name") or "").strip()
        if not name:
            continue
        entry = by_name.setdefault(name, {"student_name": name, "schools": set(), "identities": set()})
        school = str(row.get("school_name") or row.get("school") or "").strip()
        identity = str(row.get("student_id") or row.get("identity_key") or row.get("lineage_id") or "").strip()
        if school:
            entry["schools"].add(school)
        if identity:
            entry["identities"].add(identity)

    collisions = []
    for name, entry in sorted(by_name.items()):
        if len(entry["schools"]) > 1 or len(entry["identities"]) > 1:
            collisions.append({
                "student_name": name,
                "schools": sorted(entry["schools"]),
                "identities": sorted(entry["identities"]),
            })
    return collisions, bool(collisions)


def approved_grant(
    review_db: str | Path,
    *,
    student_name: str,
    school_name: str | None = None,
    submitted_at: Any = None,
    snapshot: ReadonlySnapshot | None = None,
) -> dict[str, Any]:
    """查该学生已批准且已领取的 grant 窗口；未命中返回 None。

    ``submitted_at`` 给定时只接受**覆盖该提交时刻**的窗口
    （grant_started_at ≤ 提交 ≤ grant_expires_at），窗口外不算延期。
    同名撞车时返回 ``needs_manual_match=True`` 且不返回具体 grant。
    """
    name = str(student_name or "").strip()
    if not name:
        return {"grant": None, "needs_manual_match": False, "collisions": []}

    if snapshot is not None:
        rows = snapshot.grants_for(name, school_name)
    else:
        conn = _readonly_connection(review_db)
        try:
            sql = (
                # 只 select 判定实际需要的列：老库可能没有 grant_pickup_expires_at，
                # 多 select 一列会让整条查询失败、静默退化成"无延期"，反而误判未按时。
                "SELECT request_id, student_name, school_name, status, grant_state, "
                "grant_started_at, grant_expires_at "
                "FROM answer_window_requests WHERE student_name = ?"
            )
            params: tuple[Any, ...] = (name,)
            if school_name:
                sql += " AND school_name = ?"
                params += (str(school_name).strip(),)
            rows = _named_rows(conn, sql, params)
        finally:
            if conn is not None:
                conn.close()

    return _grant_from_rows(rows, submitted_at)


def load_lineage(path: str | Path | Mapping[str, Any]) -> dict[str, Any]:
    """只读加载谱系 manifest；schema≠1 或结构非法时返回空结构。"""
    if isinstance(path, Mapping):
        data = dict(path)
    else:
        target = Path(path)
        if not target.is_file():
            return {"schema": 1, "students": []}
        try:
            data = json.loads(target.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {"schema": 1, "students": []}
    if not isinstance(data, dict) or data.get("schema") != 1 or not isinstance(data.get("students"), list):
        return {"schema": 1, "students": []}
    return data


def required_episodes(
    lineage: Mapping[str, Any], *, student_name: str, school_name: str | None = None
) -> dict[str, Any]:
    """从谱系取该学生的必看集（不用 required_videos）。同名撞车标记待人工核。"""
    name = str(student_name or "").strip()
    candidates = [
        row for row in lineage.get("students", [])
        if isinstance(row, Mapping) and str(row.get("name") or "").strip() == name
        and (not school_name or str(row.get("school") or "").strip() == str(school_name).strip())
    ]
    collisions, needs_manual = mark_name_collisions([
        {"name": row.get("name"), "school": row.get("school"), "lineage_id": row.get("lineage_id")}
        for row in candidates
    ])
    if needs_manual:
        return {"episodes": [], "needs_manual_match": True, "collisions": collisions}
    if not candidates:
        return {"episodes": [], "needs_manual_match": False, "collisions": []}
    episodes = [item for item in (candidates[0].get("episodes") or []) if isinstance(item, Mapping)]
    return {"episodes": episodes, "needs_manual_match": False, "collisions": []}


def _positive_duration(episode: Mapping[str, Any]) -> float | None:
    """视频时长只取谱系字段；required_seconds 可能为 0，绝不参与。"""
    for key in _DURATION_KEYS:
        try:
            value = float(episode.get(key) or 0)
        except (TypeError, ValueError):
            continue
        if value > 0 and value == value and value != float("inf"):
            return value
    return None


def watch_summary(
    *,
    learning_db: str | Path,
    lineage: Mapping[str, Any],
    student_name: str,
    school_name: str | None = None,
    assignment_title: str | None = None,
    snapshot: ReadonlySnapshot | None = None,
) -> dict[str, Any]:
    """只读聚合服务端观看进度。

    - 必看集：谱系 ``students[*].episodes``（assignment_title 仅用于结果标注，不参与直连）；
    - 有效秒数：``learning_sessions.effective_seconds``（学生姓名匹配 sessions.student_id）；
    - 播放位置：``learning_heartbeats.position_seconds``，只认 ``accepted=1``；
    - 有效比分母：谱系视频时长之和；时长缺失/≤0 的集跳过并列入 ``unusable_episodes``，
      全部不可用时分母为 0 → 返回 None，**不除零、不用 required_seconds 兜底**。
    """
    episodes_result = required_episodes(lineage, student_name=student_name, school_name=school_name)
    if episodes_result["needs_manual_match"]:
        return {
            "effective_watch_ratio": None, "max_position_ratio": None,
            "unusable_episodes": [], "needs_manual_match": True,
            "collisions": episodes_result["collisions"], "assignment_title": assignment_title or "",
        }

    if snapshot is not None:
        sessions = snapshot.sessions_for(student_name)
        heartbeats = snapshot.heartbeats_for([
            str(row.get("session_id") or "") for row in sessions if row.get("session_id")
        ])
    else:
        conn = _readonly_connection(learning_db)
        try:
            sessions = _named_rows(
                conn,
                "SELECT session_id, student_id, effective_seconds FROM learning_sessions WHERE student_id = ?",
                (str(student_name or "").strip(),),
            )
            session_ids = [str(row.get("session_id") or "") for row in sessions if row.get("session_id")]
            heartbeats = []
            if session_ids:
                placeholders = ",".join("?" for _ in session_ids)
                heartbeats = _named_rows(
                    conn,
                    f"SELECT session_id, video_key, position_seconds FROM learning_heartbeats "
                    f"WHERE session_id IN ({placeholders}) AND accepted = 1",
                    tuple(session_ids),
                )
        finally:
            if conn is not None:
                conn.close()

    accepted: dict[str, float] = {}
    for row in heartbeats:
        key = str(row.get("video_key") or "").strip()
        try:
            position = float(row.get("position_seconds") or 0)
        except (TypeError, ValueError):
            continue
        if key and position >= 0:
            accepted[key] = max(accepted.get(key, 0.0), position)

    return _watch_from_rows(
        sessions=sessions, accepted=accepted,
        episodes=episodes_result["episodes"], assignment_title=assignment_title,
    )


def submission_by_name_title(
    review_db: str | Path, *, student_name: str, assignment_title: str,
    snapshot: ReadonlySnapshot | None = None,
) -> dict[str, Any]:
    """按姓名 + 作业标题找服务端接收时间（checked_at→updated_at→created_at）。

    不 select assignment_key，避免调用方拿它跨库直连。同名撞车标记待人工核。
    """
    name = str(student_name or "").strip()
    title = str(assignment_title or "").strip()
    if not name or not title:
        return {"submission": None, "needs_manual_match": False, "collisions": []}

    if snapshot is not None:
        rows = snapshot.submissions_for(name, title)
    else:
        conn = _readonly_connection(review_db)
        try:
            rows = _named_rows(
                conn,
                "SELECT student_name, school_name, assignment_name, checked_at, updated_at, created_at "
                "FROM review_results WHERE student_name = ? AND assignment_name = ?",
                (name, title),
            )
        finally:
            if conn is not None:
                conn.close()

    collisions, needs_manual = mark_name_collisions(rows)
    if needs_manual:
        return {"submission": None, "needs_manual_match": True, "collisions": collisions}
    if not rows:
        return {"submission": None, "needs_manual_match": False, "collisions": []}

    row = rows[0]
    received = row.get("checked_at") or row.get("updated_at") or row.get("created_at")
    return {
        "submission": {
            "student_name": row.get("student_name"),
            "school_name": row.get("school_name"),
            "assignment_title": row.get("assignment_name"),
            "received_at": received,
        },
        "needs_manual_match": False,
        "collisions": [],
    }


# ---------------------------------------------------------------------------
# 只读内存快照：批量聚合时一次读库、多次查询，避免"每个学生各开一次连接逐条查"。
# ---------------------------------------------------------------------------

class ReadonlySnapshot:
    """一次把三份数据源读进内存，供批量按时率聚合复用。

    解决的正是"逐条打开数据库、逐条查询"的性能问题：``approved_grant``、
    ``watch_summary``、``submission_by_name_title`` 原本每次调用都新开只读连接，
    一个班 N 个学生就是 3N 次开库。构造本快照后传 ``snapshot=`` 即可全部走内存索引。

    约束（与模块口径一致）：
    - 全程只读：仅在构造时以 ``mode=ro`` 打开，读完立即关闭，绝不写库；
    - 不用假数据：内容完全来自三份真实数据源；
    - 数据新鲜度：快照是某一时刻的只读视图，长任务请按需重建，本类不做缓存失效猜测。
    """

    def __init__(
        self,
        review_db: str | Path,
        learning_db: str | Path,
        lineage: str | Path | Mapping[str, Any],
    ) -> None:
        self.lineage = load_lineage(lineage)
        self._grants_by_name: dict[str, list[dict[str, Any]]] = defaultdict(list)
        self._submissions: dict[tuple[str, str], list[dict[str, Any]]] = defaultdict(list)
        self._sessions_by_student: dict[str, list[dict[str, Any]]] = defaultdict(list)
        self._heartbeats_by_session: dict[str, list[dict[str, Any]]] = defaultdict(list)

        review = _readonly_connection(review_db)
        if review is not None:
            try:
                for row in _named_rows(
                    review,
                    "SELECT request_id, student_name, school_name, status, grant_state, "
                    "grant_started_at, grant_expires_at FROM answer_window_requests",
                    (),
                ):
                    self._grants_by_name[str(row.get("student_name") or "").strip()].append(row)
                for row in _named_rows(
                    review,
                    "SELECT student_name, school_name, assignment_name, checked_at, updated_at, created_at "
                    "FROM review_results",
                    (),
                ):
                    key = (
                        str(row.get("student_name") or "").strip(),
                        str(row.get("assignment_name") or "").strip(),
                    )
                    self._submissions[key].append(row)
            finally:
                review.close()

        learning = _readonly_connection(learning_db)
        if learning is not None:
            try:
                for row in _named_rows(
                    learning,
                    "SELECT session_id, student_id, effective_seconds FROM learning_sessions",
                    (),
                ):
                    self._sessions_by_student[str(row.get("student_id") or "").strip()].append(row)
                # accepted=1 在入库时就过滤，与 watch_summary 的口径一致。
                for row in _named_rows(
                    learning,
                    "SELECT session_id, video_key, position_seconds FROM learning_heartbeats "
                    "WHERE accepted = 1",
                    (),
                ):
                    self._heartbeats_by_session[str(row.get("session_id") or "").strip()].append(row)
            finally:
                learning.close()

    def grants_for(self, name: str, school_name: str | None = None) -> list[dict[str, Any]]:
        rows = list(self._grants_by_name.get(name.strip(), []))
        if school_name:
            school = str(school_name).strip()
            rows = [row for row in rows if str(row.get("school_name") or "").strip() == school]
        return rows

    def submissions_for(self, name: str, title: str) -> list[dict[str, Any]]:
        return list(self._submissions.get((name.strip(), title.strip()), []))

    def sessions_for(self, student_name: str) -> list[dict[str, Any]]:
        return list(self._sessions_by_student.get(str(student_name or "").strip(), []))

    def heartbeats_for(self, session_ids: list[str]) -> list[dict[str, Any]]:
        wanted = {str(value) for value in session_ids if value}
        return [
            row for row in (
                item for sid in wanted for item in self._heartbeats_by_session.get(sid, [])
            )
        ]


def _grant_from_rows(rows: list[dict[str, Any]], submitted_at: Any) -> dict[str, Any]:
    """从已加载的 grant 行里挑覆盖提交时刻的已批准窗口（纯函数，供快照与直连共用）。"""
    collisions, needs_manual = mark_name_collisions(rows)
    if needs_manual:
        return {"grant": None, "needs_manual_match": True, "collisions": collisions}
    submitted_dt = _as_datetime(submitted_at)
    best: dict[str, Any] | None = None
    for row in rows:
        if str(row.get("status") or "") != "approved":
            continue
        state = str(row.get("grant_state") or "").strip()
        if state not in ("", "active"):
            continue
        started = _as_datetime(row.get("grant_started_at"))
        expires = _as_datetime(row.get("grant_expires_at"))
        if started is None or expires is None or expires <= started:
            continue
        if submitted_dt is not None and not (started <= submitted_dt <= expires):
            continue
        if best is None or expires > _as_datetime(best["grant_expires_at"]):
            best = {
                "request_id": row.get("request_id"),
                "student_name": row.get("student_name"),
                "school_name": row.get("school_name"),
                "grant_started_at": row.get("grant_started_at"),
                "grant_expires_at": row.get("grant_expires_at"),
            }
    return {"grant": best, "needs_manual_match": False, "collisions": []}


def _watch_from_rows(
    *,
    sessions: list[dict[str, Any]],
    accepted: dict[str, float],
    episodes: list[Mapping[str, Any]],
    assignment_title: str | None,
) -> dict[str, Any]:
    """从已加载的行算观看比例（纯函数，供快照与直连共用）。"""
    total_effective = 0.0
    for row in sessions:
        try:
            value = float(row.get("effective_seconds") or 0)
        except (TypeError, ValueError):
            value = 0.0
        total_effective += max(0.0, value)

    total_duration = 0.0
    unusable: list[str] = []
    positions: list[float] = []
    for episode in episodes:
        key = str(episode.get("key") or "").strip()
        duration = _positive_duration(episode)
        if not key or duration is None:
            unusable.append(key or "(无 key)")
            continue
        total_duration += duration
        positions.append(min(1.0, accepted.get(key, 0.0) / duration))

    if total_duration <= 0:
        effective_ratio = None
        position_ratio = None
    else:
        effective_ratio = min(1.0, total_effective / total_duration)
        position_ratio = min(positions) if positions else 0.0

    return {
        "effective_watch_ratio": effective_ratio,
        "max_position_ratio": position_ratio,
        "unusable_episodes": unusable,
        "needs_manual_match": False,
        "collisions": [],
        "assignment_title": assignment_title or "",
    }

# ---------------------------------------------------------------------------
# M4 endpoint layer (2026-11-26 M4 SC-04a, moved in verbatim 2026-12-04).
# build_insights() backs teacher GET /api/assignments/insights/ and is also
# reused by the learning library. Relation to the Feng layer above: the two
# layers do NOT share a data source -- this layer reads the cloud-profile
# snapshot + Assignment table and judges per episode (0.85/0.90 formal
# definition, confirmed 2026-12-04 D7); the Feng layer reads the three raw
# stores, aggregates per
# assignment, and performs no on-time judgement.
# Grant window (wired 2026-12-05, staging): build_insights() consults
# answer_window_requests (same review DB) through _grant_from_rows() -- the
# same pure Feng filter approved_grant() uses -- for each episode receipt:
# a receipt inside an approved window (status=approved, grant_state empty or
# active) whose expiry is later than Assignment.deadline_at is judged against
# the window expiry instead. Same rule as selectors.is_on_time(grant=...).
# Grant rows are loaded once inside the review-store connection and grouped
# by (school, student); a review DB without the table yields no grants.
# ---------------------------------------------------------------------------

WATCH_EFFECTIVE_MIN = 0.85
WATCH_POSITION_MIN = 0.90
UNSET = "未设置"

DEFINITION = (
    "一集算按时，当且仅当看完（effective_watch_ratio>=0.85 且 "
    "max_position_ratio>=0.90）且有回执（received_at 存在）且回执时间不晚于"
    "有效截止时间；总集数为 0 或无截止时间时 on_time_rate 为「未设置」。"
    "回执时间在已批准的延期窗口内且窗口到期日晚于有效截止时间时，"
    "按窗口到期时间判定。"
)


def received_stamp(row) -> str:
    """回执时间：checked_at 优先，再 updated_at、再 created_at。"""
    get = row.get if isinstance(row, dict) else row.__getitem__
    for name in ("checked_at", "updated_at", "created_at"):
        try:
            value = get(name)
        except (KeyError, IndexError, TypeError):
            value = ""
        if value is None:
            continue
        text = str(value).strip()
        if text:
            return text
    return ""


def _parse_stamp(text: str):
    """把回执/截止时间串解析成带时区的 datetime；解析失败返回 None。"""
    text = str(text or "").strip()
    if not text:
        return None
    try:
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=dt_timezone.utc)
    return parsed


def _ratio(numerator, duration):
    """比例 = 分子 / 谱系片长；分母为 0 或缺失时返回 None，不返回 0。"""
    try:
        total = float(duration)
    except (TypeError, ValueError):
        return None
    if total <= 0:
        return None
    try:
        value = float(numerator) / total
    except (TypeError, ValueError):
        return None
    return round(min(max(value, 0.0), 1.0), 4)


def _safe_float(value):
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    if number != number or number in (float("inf"), float("-inf")):
        return None
    return max(0.0, number)


def _episode_ratios(item: dict):
    """一集的两个比例。只读快照里的 watch_summary；分母为 0 时返回 None。"""
    summary = item.get("watch_summary") if isinstance(item, dict) else None
    if not isinstance(summary, dict):
        return None, None, None
    duration = _safe_float(summary.get("duration_seconds"))
    if duration is None or duration <= 0:
        return None, None, None
    effective = _ratio(summary.get("effective_watch_seconds"), duration)
    position = _ratio(summary.get("max_position_seconds"), duration)
    if effective is None:
        effective = _safe_float(summary.get("effective_watch_ratio"))
        effective = round(min(effective, 1.0), 4) if effective is not None else None
    if position is None:
        position = _safe_float(summary.get("max_position_ratio"))
        position = round(min(position, 1.0), 4) if position is not None else None
    return effective, position, duration


def _video_ids_for_item(item: dict, item_id: str) -> set[str]:
    """一集在回执里可能出现的视频标识：快照 item id 与 URL 的 SHA1 前 10 位。"""
    ids = set()
    if item_id:
        ids.add(str(item_id).strip())
    url = str(item.get("url") or "").strip()
    if url:
        ids.add(hashlib.sha1(url.encode("utf-8", errors="ignore")).hexdigest()[:10])
    return {value for value in ids if value}


def _evidence_by_episode(rows, video_to_episode: dict[str, set[str]]):
    """回执行按集归集：每集取能证明它的回执里最晚的 received_at。

    证据只认两条路（与 course_lineage 同一套映射）：回执里写明的
    video_url 直接算集键；video_id 只有在唯一对应一集时才算。
    不拿 assignment_key 直连。
    """
    by_episode: dict[str, str] = {}
    for row in rows:
        stamp = received_stamp(row)
        if not stamp:
            continue
        try:
            extra = json.loads(str(row.get("extra_json") or "{}"))
        except (TypeError, ValueError):
            extra = {}
        if not isinstance(extra, dict):
            extra = {}
        video_ids: set[str] = set()
        direct_keys: set[str] = set()
        for item in extra.get("answer_window_evidence") or []:
            if not isinstance(item, dict):
                continue
            video_id = str(item.get("video_id") or "").strip()
            video_url = str(item.get("video_url") or "").strip()
            if video_id:
                video_ids.add(video_id)
            if video_id and video_url:
                expected = hashlib.sha1(video_url.encode("utf-8", errors="ignore")).hexdigest()[:10]
                if video_id == expected:
                    key = episode_key(video_url)
                    if key:
                        direct_keys.add(key)
        answers = extra.get("answers")
        if isinstance(answers, dict):
            video_ids.update(str(value).strip() for value in answers if str(value).strip())
        marker = extra.get("progress_marker")
        if not video_ids and isinstance(marker, dict) and marker.get("video_id"):
            video_ids.add(str(marker["video_id"]).strip())
        keys = set(direct_keys)
        for video_id in video_ids:
            candidates = video_to_episode.get(video_id, set())
            if len(candidates) == 1:
                keys.update(candidates)
        for key in keys:
            if not by_episode.get(key) or stamp >= by_episode[key]:
                by_episode[key] = stamp
    return by_episode


def _matching_courses(snapshot: dict, assignment_title: str) -> list[dict]:
    """快照里 markdown 文件名与作业名精确相等的课程块；不做写法兼容。"""
    courses = (snapshot.get("progress") or {}).get("courses") if isinstance(snapshot, dict) else None
    if not isinstance(courses, dict):
        return []
    matched = []
    for course in courses.values():
        if not isinstance(course, dict):
            continue
        basename = str(course.get("markdown_path") or "").replace("\\", "/").rsplit("/", 1)[-1]
        if basename and basename == assignment_title:
            matched.append(course)
    return matched


def _effective_deadline(school_name: str, assignment_title: str):
    """有效截止时间：同一学校同一标题的 Assignment。

    返回 (deadline_datetime | None, collision | None)；同一学校同一标题
    下多个不同的截止时间算撞车，不合并、不猜。
    """
    titles = {assignment_title}
    if assignment_title.endswith(".md"):
        titles.add(assignment_title[:-3])
    else:
        titles.add(assignment_title + ".md")
    rows = list(
        Assignment.objects.filter(school_name=school_name, title__in=titles).values(
            "assignment_id", "deadline_at"
        )
    )
    if not rows:
        return None, None
    deadlines = {row["deadline_at"] for row in rows if row["deadline_at"] is not None}
    if len(deadlines) > 1:
        return None, {
            "reason": "assignment_title_has_multiple_deadlines",
            "candidates": sorted({str(row["assignment_id"] or "") for row in rows if row["assignment_id"]}),
        }
    if len(deadlines) == 1:
        return next(iter(deadlines)), None
    return None, None


def _inactive_identities() -> set[tuple[str, str]]:
    """停用账号（user.is_active=False）的 (学校, 姓名)，排除用。"""
    try:
        rows = Profile.objects.filter(user__is_active=False).values_list("school_name", "student_name")
    except Exception:  # noqa: BLE001 - 账号表不可用时不拦住只读查询
        return set()
    return {(str(school or "").strip(), str(name or "").strip()) for school, name in rows}


def build_insights(school_name: str = "", assignment_title: str = "", student_name: str = "") -> dict:
    """组装一份按时率洞察。只读；撞车时返回 needs_manual_match，不合并。"""
    school_name = str(school_name or "").strip()
    assignment_title = str(assignment_title or "").strip()
    student_name = str(student_name or "").strip()
    if len(school_name) > 128 or len(assignment_title) > 256 or len(student_name) > 64:
        raise ValueError("invalid_params")
    if not assignment_title:
        raise ValueError("missing_assignment_title")

    try:
        with _review_store_connection(settings.REVIEW_DATABASE_PATH) as connection:
            tables = {
                str(row["name"])
                for row in connection.execute(
                    "SELECT name FROM sqlite_master WHERE type='table'"
                ).fetchall()
            }
            if "student_cloud_profiles" not in tables:
                return {
                    "ok": True,
                    "metric": "on_time_insights",
                    "school_name": school_name or None,
                    "assignment_title": assignment_title,
                    "student_name": student_name or None,
                    "definition": DEFINITION,
                    "students": [],
                    "summary": {"student_count": 0, "on_time_rate_unset": 0},
                    "note": "服务端还没有学生云档案",
                }
            columns = {
                str(row["name"])
                for row in connection.execute("PRAGMA table_info(review_results)").fetchall()
            }
            stamp_columns = [name for name in ("checked_at", "updated_at", "created_at") if name in columns]
            sql = "SELECT student_name, school_name, snapshot_json, updated_at FROM student_cloud_profiles"
            params: list = []
            if school_name:
                sql += " WHERE school_name = ?"
                params.append(school_name)
            if student_name:
                sql += (" AND " if params else " WHERE ") + "student_name = ?"
                params.append(student_name)
            sql += " ORDER BY updated_at DESC LIMIT 2000"
            profiles = [dict(item) for item in connection.execute(sql, tuple(params)).fetchall()]
            review_sql = (
                "SELECT student_name, school_name, assignment_name, learning_day_key, "
                + ", ".join(stamp_columns)
                + ", extra_json FROM review_results WHERE assignment_name = ?"
            )
            review_params: list = [assignment_title]
            if school_name:
                review_sql += " AND school_name = ?"
                review_params.append(school_name)
            reviews = [dict(item) for item in connection.execute(review_sql, tuple(review_params)).fetchall()]
            # Grant window rows (same review DB, one query per call; grouped
            # by identity so the per-student loop below does dict lookups).
            # Guarded by table + column presence: older review DBs may lack
            # answer_window_requests entirely, and a SELECT naming a missing
            # column would fail the whole call instead of yielding no grants.
            grants_by_identity: dict[tuple[str, str], list] = {}
            if "answer_window_requests" in tables:
                grant_columns = {
                    str(row["name"])
                    for row in connection.execute(
                        "PRAGMA table_info(answer_window_requests)"
                    ).fetchall()
                }
                grant_needed = {
                    "request_id", "student_name", "school_name", "status",
                    "grant_state", "grant_started_at", "grant_expires_at",
                }
                if grant_needed <= grant_columns:
                    grant_sql = (
                        "SELECT request_id, student_name, school_name, status, grant_state, "
                        "grant_started_at, grant_expires_at FROM answer_window_requests"
                    )
                    grant_params: list = []
                    if school_name:
                        grant_sql += " WHERE school_name = ?"
                        grant_params.append(school_name)
                    if student_name:
                        grant_sql += (" AND " if grant_params else " WHERE ") + "student_name = ?"
                        grant_params.append(student_name)
                    for grow in connection.execute(grant_sql, tuple(grant_params)).fetchall():
                        gidentity = (
                            str(grow["school_name"] or "").strip(),
                            str(grow["student_name"] or "").strip(),
                        )
                        grants_by_identity.setdefault(gidentity, []).append(dict(grow))
    except ReviewDataError as error:
        return {
            "ok": False,
            "error": "review_store_unavailable",
            "message": str(error),
            "metric": "on_time_insights",
        }

    # 同名不同校：只给姓名没给学校、且该姓名落在多所学校时撞车，不合并。
    if student_name and not school_name:
        schools = sorted({str(row["school_name"] or "").strip() for row in profiles if str(row["school_name"] or "").strip()})
        if len(schools) > 1:
            return {
                "ok": False,
                "error": "needs_manual_match",
                "reason": "student_name_in_multiple_schools",
                "candidates": schools,
                "metric": "on_time_insights",
            }

    inactive = _inactive_identities()
    reviews_by_identity: dict[tuple[str, str], list] = {}
    for row in reviews:
        identity = (str(row["school_name"] or "").strip(), str(row["student_name"] or "").strip())
        reviews_by_identity.setdefault(identity, []).append(row)

    students = []
    unset_count = 0
    for row in profiles:
        identity = (str(row["school_name"] or "").strip(), str(row["student_name"] or "").strip())
        if not identity[0] or not identity[1]:
            continue
        if identity in inactive:
            continue
        try:
            snapshot = json.loads(row["snapshot_json"] or "{}")
        except (TypeError, ValueError):
            continue
        courses = _matching_courses(snapshot, assignment_title)
        if not courses:
            continue
        student_entry: dict = {
            "student_name": identity[1],
            "school_name": identity[0],
            "assignment_title": assignment_title,
            "received_at": None,
            "effective_deadline": None,
            "episodes": [],
            "on_time_count": 0,
            "total_episodes": 0,
            "unkeyed_items": 0,
            "on_time_rate": None,
            "on_time_note": "",
            "needs_manual_match": None,
        }
        if len({str(course.get("markdown_path") or "") for course in courses}) > 1:
            student_entry["needs_manual_match"] = {
                "reason": "assignment_title_matches_multiple_courses",
                "candidates": sorted({str(course.get("markdown_path") or "") for course in courses}),
            }
            student_entry["on_time_note"] = "同名作业对应多份课程档案，需人工确认"
            unset_count += 1
            students.append(student_entry)
            continue
        course = courses[0]
        items = course.get("items") if isinstance(course.get("items"), dict) else {}
        episodes = []
        video_to_episode: dict[str, set[str]] = {}
        for item_id, item in items.items():
            if not isinstance(item, dict) or item.get("active") is False:
                continue
            url = str(item.get("url") or "").strip()
            key = episode_key(url) if url else None
            if not key:
                student_entry["unkeyed_items"] += 1
                continue
            try:
                number = int(item.get("video_number") or item.get("index") or 0)
            except (TypeError, ValueError):
                number = 0
            effective, position, _duration = _episode_ratios(item)
            episodes.append({
                "key": key,
                "title": str(item.get("title") or ""),
                "video_number": number,
                "effective_watch_ratio": effective,
                "max_position_ratio": position,
                "received_at": None,
                "on_time": None,
                "grant_applied": False,
            })
            for video_id in _video_ids_for_item(item, str(item.get("id") or item_id or "")):
                video_to_episode.setdefault(video_id, set()).add(key)
        episodes.sort(key=lambda episode: (episode["video_number"], episode["title"]))
        student_rows = reviews_by_identity.get(identity, [])
        evidence = _evidence_by_episode(student_rows, video_to_episode)
        stamps = [received_stamp(row) for row in student_rows]
        stamps = [stamp for stamp in stamps if stamp]
        if stamps:
            student_entry["received_at"] = max(stamps)
        deadline, collision = _effective_deadline(identity[0], assignment_title)
        if collision is not None:
            student_entry["needs_manual_match"] = collision
            student_entry["on_time_note"] = "同一作业有多个不同的截止时间，需人工确认"
            unset_count += 1
            students.append(student_entry)
            continue
        if deadline is not None:
            student_entry["effective_deadline"] = deadline.astimezone(dt_timezone.utc).isoformat().replace("+00:00", "Z")
        deadline_parsed = _parse_stamp(student_entry["effective_deadline"] or "")
        on_time_count = 0
        grant_count = 0
        for episode in episodes:
            episode["received_at"] = evidence.get(episode["key"])
            received = _parse_stamp(episode["received_at"] or "")
            qualified = (
                episode["effective_watch_ratio"] is not None
                and episode["max_position_ratio"] is not None
                and episode["effective_watch_ratio"] >= WATCH_EFFECTIVE_MIN
                and episode["max_position_ratio"] >= WATCH_POSITION_MIN
            )
            # Grant window (Feng semantics, same as selectors.is_on_time):
            # a receipt inside an approved window whose expiry is later than
            # the assignment deadline is judged against the window expiry.
            # _grant_from_rows() is the same pure filter approved_grant()
            # uses; a collision there yields no grant (deadline still judges).
            due = deadline_parsed
            if received is not None and deadline_parsed is not None:
                grant_result = _grant_from_rows(
                    grants_by_identity.get(identity, []), episode["received_at"]
                )
                grant = grant_result["grant"] if not grant_result["needs_manual_match"] else None
                if grant is not None:
                    expires = _as_datetime(grant.get("grant_expires_at"))
                    started = _as_datetime(grant.get("grant_started_at"))
                    covers = expires is not None and (started is None or started <= received <= expires)
                    if covers and expires > due:
                        due = expires
                        episode["grant_applied"] = received > deadline_parsed
            if deadline_parsed is None:
                episode["on_time"] = None
            else:
                episode["on_time"] = bool(qualified and received is not None and received <= due)
            if episode["on_time"]:
                on_time_count += 1
            if episode["grant_applied"]:
                grant_count += 1
        total = len(episodes)
        student_entry["episodes"] = episodes
        student_entry["total_episodes"] = total
        student_entry["on_time_count"] = on_time_count
        if total == 0:
            student_entry["on_time_rate"] = UNSET
            student_entry["on_time_note"] = "该作业下没有带 BV 集键的视频，分母为空"
            unset_count += 1
        elif deadline_parsed is None:
            student_entry["on_time_rate"] = UNSET
            student_entry["on_time_note"] = "该作业没有截止时间，无法判定按时"
            unset_count += 1
        else:
            student_entry["on_time_rate"] = round(on_time_count / total, 4)
            if grant_count:
                student_entry["on_time_note"] = f"其中 {grant_count} 集经批准延期窗口计入按时"
        students.append(student_entry)

    students.sort(key=lambda item: (item["received_at"] or "", item["student_name"]), reverse=True)
    return {
        "ok": True,
        "metric": "on_time_insights",
        "school_name": school_name or None,
        "assignment_title": assignment_title,
        "student_name": student_name or None,
        "definition": DEFINITION,
        "students": students,
        "summary": {"student_count": len(students), "on_time_rate_unset": unset_count},
    }
