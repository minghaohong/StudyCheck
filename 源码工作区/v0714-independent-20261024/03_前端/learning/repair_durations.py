"""学习记录的时长自愈：把旧版解析器写坏的分母修回真实时长。

背景（v11 课程册事故）：``duration`` 全空让 ``watch_required_seconds=0``，运行时
回落到 20 分钟兜底；学生机上的 ``learning_progress.json`` 因此可能写着
``duration_seconds: 1200`` / ``max_position_seconds: 701``，而这张卡实际只有
41 秒。配置修好、重新解析之后，**旧记录不会自己变好**：``watch_summary`` 的
分母还是 1200，学生被卡在 58%，永远到不了完成阈值，还以为自己看完了。

本模块只动「度量字段」：

- ``watch_sessions[].duration_seconds`` → 声明时长
- ``watch_sessions[].max_position_seconds`` / ``last_position_seconds`` → 钳到声明时长
- ``watch_summary`` → 用 ``progress_io.compute_watch_summary`` 重算（唯一实现）

绝不碰 ``answers`` / ``attachments`` / ``self_check_*`` / ``submissions`` /
``homework_*`` / ``completed`` / ``completed_at``；每次修复前都做一次
``_protected_fingerprint`` 比对，一旦有变化直接抛错、不落盘。

``watched_seconds`` 有意不钳：同一集反复回看会真的超过单集时长，钳掉等于删掉
学生的观看证据；只有「播放位置」有「不可能超过媒体长度」这个硬上界。

三个容易踩的约束（都是实测踩出来的）：

1. **不能走 ``progress_io.save_progress`` 落盘**：它的 ``_merge_watch_session``
   对三个度量键取 ``max()``，磁盘上的 1200 会把内存里修好的 41 抬回去。所以
   磁盘侧由 :func:`patch_progress_file` 只回写报告里点名的那几个会话。
2. **闸门按课程记，不按进程记**：学生有 3 门课时只打开过一门，全局闸门会让另外
   两门永远不修（``learning/first_run.py`` 那种「同版本只跑一次」就是死在这里）。
3. **要挂在「配置已经重生成之后」的位置**：``task_config`` 还没重生成时声明时长
   是空的，跑了也白跑，而且会把闸门记成已修。推荐挂在
   ``workflows.course_view._build_course_view``。

命令行::

    python -m learning.repair_durations --progress <progress.json> --config <task_config.json> --dry-run
    python -m learning.repair_durations --progress <progress.json> --config <task_config.json>
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import sys
import time
from copy import deepcopy
from datetime import datetime
from pathlib import Path
from typing import Any

from learning import md_parser, progress_io
from storage.file_lock import exclusive_file_lock

DATA_REPAIR_REVISION = 1
REPAIR_STATE_NAME = "data_repair_state.json"

# 声明时长与记录时长差多少才算「坏」：41 秒的卡差 0.4 秒是探针精度，不该动。
DURATION_TOLERANCE_RATIO = 0.05
DURATION_MIN_TOLERANCE_SECONDS = 30.0

# 只读保护字段：修复前后必须逐字节一致。
PROTECTED_ITEM_KEYS = (
    "answers",
    "attachments",
    "self_check_state",
    "self_check_status",
    "self_check_updated_at",
    "self_check_submission_id",
    "self_check_content_sha256",
    "submissions",
    "submission_status",
    "homework_status",
    "homework_updated_at",
    "homework_state_updated_at",
    "homework_files",
    "homework_attachment_count",
    "completed",
    "completed_at",
    "completion_state_updated_at",
    "local_data_cleaned",
    "local_data_cleaned_at",
)

# 播放位置：物理上不可能超过媒体长度。
POSITION_KEYS = ("max_position_seconds", "last_position_seconds")


def _as_float(value: Any, default: float = 0.0) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return default
    if number != number or number in (float("inf"), float("-inf")):
        return default
    return max(default, number)


def _as_int(value: Any) -> int:
    try:
        return int(float(value))
    except (TypeError, ValueError):
        return 0


def _tolerance(declared: float) -> float:
    return max(declared * DURATION_TOLERANCE_RATIO, DURATION_MIN_TOLERANCE_SECONDS)


def declared_seconds_by_url(task_config: dict[str, Any]) -> dict[str, int]:
    """从 task_config 取「每张卡的真实时长」，按 url 索引。

    只用 ``video_duration_seconds`` 或 md 声明时长，**不用**
    ``watch_required_seconds``：后者可能是老师设的最低观看量（小于媒体长度），
    拿它当分母会把门槛越修越松。

    **尾部斜杠要容错**：卡上的 url 来自 md 原文，配置里的 url 来自解析器，
    同一个视频一个带 ``/`` 一个不带，精确匹配就会整门课「一集片长都没有」
    （现场 281 条就是这么被放大的）。两种写法都登记，查询侧也按两种查。
    """
    result: dict[str, int] = {}
    for task in (task_config or {}).get("video_tasks") or []:
        if not isinstance(task, dict):
            continue
        url = str(task.get("url") or "").strip()
        if not url:
            continue
        declared = _as_int(task.get("video_duration_seconds"))
        if declared <= 0:
            declared = md_parser.parse_duration_text(str(task.get("duration") or ""))
        if declared > 0:
            result[url] = declared
            result.setdefault(url.rstrip("/"), declared)
    return result


def declared_seconds_for_url(declared_by_url: dict[str, int], url: Any) -> int:
    """按 url 查声明片长，容忍「带不带尾部斜杠」两种写法。

    卡上的 url 抄自 md 原文，配置里的 url 出自解析器，同一个视频经常一个带
    ``/`` 一个不带。精确匹配一旦落空，整门课的片长都会被判成「不知道」。
    """
    key = str(url or "").strip()
    if not key:
        return 0
    for candidate in (key, key.rstrip("/")):
        value = declared_by_url.get(candidate)
        if value:
            return int(value)
    return 0


def _protected_fingerprint(item: dict[str, Any]) -> str:
    snapshot = {key: item.get(key) for key in PROTECTED_ITEM_KEYS if key in item}
    return json.dumps(snapshot, ensure_ascii=False, sort_keys=True, default=str)


def _plan_item(item: dict[str, Any], declared: int) -> list[dict[str, Any]]:
    """算出这张卡要改哪些会话；不改数据，只给计划。"""
    sessions = item.get("watch_sessions")
    if not isinstance(sessions, dict):
        return []
    plans: list[dict[str, Any]] = []
    tolerance = _tolerance(declared)
    for session_id, session in sessions.items():
        if not isinstance(session, dict):
            continue
        duration = _as_float(session.get("duration_seconds"))
        max_position = _as_float(session.get("max_position_seconds"))
        watched = _as_float(session.get("watched_seconds"))
        # 空会话（没任何观看动作）不伪造分母。
        if duration <= 0 and max_position <= 0 and watched <= 0:
            continue
        duration_broken = duration <= 0 or abs(duration - declared) > tolerance
        last_position = _as_float(session.get("last_position_seconds"))
        is_low = session.get("supervision_mode") == "official_page_low"
        if is_low:
            # 全队口径：低监管（官方页面计时）的 position 一律不成立。它来自服务端
            # 作业级墙钟（``playback_controller`` 写的 ``min(effective, required)``，
            # timer 键是「学生+作业」，不是单张卡），钳进片长等于凭空造出「看到 100%」。
            # 所以只要还有非 0 位置就清掉，分母单独修成声明时长。
            position_dirty = max_position != 0 or last_position != 0
            if not duration_broken and not position_dirty:
                continue
            after_positions = (0.0, 0.0)
        else:
            position_overshoot = max(max_position, last_position) > declared + tolerance
            if not duration_broken and not position_overshoot:
                continue
            after_positions = (
                round(min(max_position, float(declared)), 2),
                round(min(last_position, float(declared)), 2),
            )
        plans.append(
            {
                "session_id": str(session_id),
                "supervision_mode": str(session.get("supervision_mode") or ""),
                "before": {
                    "duration_seconds": session.get("duration_seconds"),
                    "max_position_seconds": session.get("max_position_seconds"),
                    "last_position_seconds": session.get("last_position_seconds"),
                },
                "after": {
                    "duration_seconds": round(float(declared), 2),
                    "max_position_seconds": after_positions[0],
                    "last_position_seconds": after_positions[1],
                },
            }
        )
    return plans


def _apply_plan(item: dict[str, Any], plans: list[dict[str, Any]]) -> None:
    sessions = item.get("watch_sessions")
    if not isinstance(sessions, dict):
        return
    for plan in plans:
        session = sessions.get(plan["session_id"])
        if not isinstance(session, dict):
            continue
        session["duration_seconds"] = plan["after"]["duration_seconds"]
        for key in POSITION_KEYS:
            session[key] = plan["after"][key]
    item["watch_summary"] = progress_io.compute_watch_summary(item)


def repair_course(course: dict[str, Any], by_url: dict[str, int], *, dry_run: bool = False) -> dict[str, Any]:
    """修一门课里所有对得上的卡；返回这门课的修复报告。"""
    items = course.get("items") if isinstance(course.get("items"), dict) else {}
    report: dict[str, Any] = {
        "items_scanned": len(items),
        "items_matched": 0,
        "items_changed": 0,
        "unmatched_items": 0,
        "changes": [],
    }
    for video_id, item in items.items():
        if not isinstance(item, dict):
            continue
        url = str(item.get("url") or "").strip()
        declared = by_url.get(url)
        if not declared:
            report["unmatched_items"] += 1
            continue
        report["items_matched"] += 1
        changes = repair_item_watch_durations(item, declared, video_id=str(video_id), dry_run=dry_run)
        if changes:
            report["items_changed"] += 1
            report["changes"].extend(changes)
    return report


def repair_item_watch_durations(
    item: dict[str, Any],
    declared_seconds: int,
    *,
    video_id: str = "",
    dry_run: bool = False,
) -> list[dict[str, Any]]:
    """修单张卡（内存），返回变更列表；没有变更返回空列表。

    ``course_view`` 里必须**逐卡**调用，而且要在
    ``progress_store.recover_watch_state_from_log`` **之后**：``watch_log.json``
    还留着 1200 秒的旧事件，恢复逻辑按 ``max()`` 合并，会把刚修好的值再抬回去。
    """
    declared = _as_int(declared_seconds)
    if declared <= 0 or not isinstance(item, dict):
        return []
    plans = _plan_item(item, declared)
    if not plans:
        return []
    summary_before = _summary_before(item, plans)
    draft = deepcopy(item)
    _apply_plan(draft, plans)
    fingerprint = _protected_fingerprint(item)
    if not dry_run:
        _apply_plan(item, plans)
        if _protected_fingerprint(item) != fingerprint:
            # 不该发生：这里只有度量字段在动。真发生了就整张卡不修。
            raise RuntimeError(f"修复动到了受保护字段，已中止：item={video_id or item.get('url')}")
    return [
        {
            "video_id": str(video_id),
            "title": str(item.get("title") or ""),
            "url": str(item.get("url") or ""),
            "declared_seconds": declared,
            "sessions": plans,
            "summary_before": summary_before,
            "summary_after": draft.get("watch_summary"),
        }
    ]


def patch_course_changes(
    progress_path: Path, course_key: str, changes: list[dict[str, Any]], *, dry_run: bool = False
) -> dict[str, Any]:
    """把逐卡变更一次性回写磁盘（course_view 逐卡修完后调一次）。"""
    if not changes:
        return {"ok": True, "patched_items": 0}
    return patch_progress_file(
        progress_path,
        {"revision": DATA_REPAIR_REVISION, "courses": [{"course_key": str(course_key), "changes": changes}]},
        dry_run=dry_run,
    )


def _summary_before(item: dict[str, Any], plans: list[dict[str, Any]]) -> dict[str, Any]:
    """按修复前的会话值算一份 summary，给报告做 before/after 对照。"""
    draft = deepcopy(item)
    sessions = draft.get("watch_sessions") if isinstance(draft.get("watch_sessions"), dict) else {}
    for plan in plans:
        session = sessions.get(plan["session_id"])
        if not isinstance(session, dict):
            continue
        for key in ("duration_seconds", *POSITION_KEYS):
            session[key] = plan["before"][key]
    return progress_io.compute_watch_summary(draft)


def repair_progress(
    progress: dict[str, Any],
    by_url: dict[str, int],
    *,
    course_keys: list[str] | None = None,
    dry_run: bool = False,
) -> dict[str, Any]:
    """修整份 progress（纯内存）；返回整体报告。"""
    courses = progress.get("courses") if isinstance(progress.get("courses"), dict) else {}
    wanted = [str(key) for key in course_keys or []]
    report: dict[str, Any] = {
        "revision": DATA_REPAIR_REVISION,
        "dry_run": bool(dry_run),
        "items_changed": 0,
        "courses": [],
    }
    for course_key, course in courses.items():
        if not isinstance(course, dict):
            continue
        if wanted and str(course_key) not in wanted:
            continue
        course_report = repair_course(course, by_url, dry_run=dry_run)
        course_report["course_key"] = str(course_key)
        if course_report["items_matched"] == 0:
            course_report["skipped_reason"] = "no_declared_duration"
        report["courses"].append(course_report)
        report["items_changed"] += course_report["items_changed"]
    return report


def _replace_with_retry(tmp_path: Path, target: Path, *, attempts: int = 5) -> None:
    """把临时文件原子替换为目标文件；WinError 5（占用）时退避重试。

    Windows 的 ``Path.replace`` 在目标文件被其他进程/杀软短暂占用时会报
    PermissionError（WinError 5）；多数占用在 1 秒内释放，重试即可。重试
    全部失败才抛错，让调用方按既有降级路径处理（记日志、defer，不静默丢数据）。
    非权限类 OSError（如目标目录消失）重试没有意义，直接抛。
    """
    delay = 0.1
    last_exc: PermissionError | None = None
    for attempt in range(attempts):
        try:
            tmp_path.replace(target)
            return
        except PermissionError as exc:
            last_exc = exc
            if attempt + 1 >= attempts:
                break
            time.sleep(delay)
            delay = min(delay * 2, 0.8)
        except OSError:
            raise
    assert last_exc is not None
    raise last_exc


# 自愈/补录审计日志（P2，2026-11-29 播放卡顿修复）：每次回写磁盘都要留一条
# 可审计记录（操作人、来源、前后值、依据），避免补录值与播放会话对不上时
# 无据可查。只追加、不阻塞主流程；写日志失败一律吞掉。
AUDIT_LOG_NAME = "duration_repair_audit.log"


def _audit_operator() -> str:
    """操作人：优先取当前学生名，取不到按 local（本机自愈）。"""
    try:
        from storage import path_context

        raw = json.loads(Path(path_context.UI_STATE_PATH).read_text(encoding="utf-8"))
        name = str(raw.get("student_name") or "").strip()
        if name:
            return name
    except Exception:
        pass
    return "local"


def _audit_repair_events(
    *,
    source: str,
    course_key: str,
    changes: list[dict[str, Any]],
    progress_path: Path,
) -> None:
    """把一次回写的每条会话变更记成审计日志（JSON Lines，一行一条）。

    每条含：时间、操作人、来源、课程、视频、会话、字段、前后值、依据
    （声明时长）。日志写失败不抛错、不影响主流程。
    """
    try:
        from storage import path_context

        log_path = Path(path_context.LOGS_DIR) / AUDIT_LOG_NAME
        log_path.parent.mkdir(parents=True, exist_ok=True)
        operator = _audit_operator()
        stamp = datetime.now().isoformat(timespec="seconds")
        lines: list[str] = []
        for change in changes or []:
            video_id = str(change.get("video_id") or "")
            title = str(change.get("title") or "")
            declared = change.get("declared_seconds")
            for plan in change.get("sessions") or []:
                before = plan.get("before") or {}
                after = plan.get("after") or {}
                for key in ("duration_seconds", "max_position_seconds", "last_position_seconds"):
                    if before.get(key) == after.get(key):
                        continue
                    lines.append(json.dumps({
                        "ts": stamp,
                        "operator": operator,
                        "source": source,
                        "progress": str(progress_path),
                        "course_key": str(course_key),
                        "video_id": video_id,
                        "title": title,
                        "session_id": str(plan.get("session_id") or ""),
                        "supervision_mode": str(plan.get("supervision_mode") or ""),
                        "field": key,
                        "before": before.get(key),
                        "after": after.get(key),
                        "basis": {"declared_seconds": declared},
                    }, ensure_ascii=False))
        if not lines:
            return
        with log_path.open("a", encoding="utf-8") as handle:
            handle.write("\n".join(lines) + "\n")
    except Exception:
        pass


def _write_json_atomic(path: Path, payload: dict[str, Any]) -> None:
    """原子写 JSON：先写同目录临时文件再 replace。

    2026-11-29 播放卡顿修复（WinError 5）：
    - 临时文件用唯一名（pid + 纳秒时间戳），避免上一次残留的固定名
      ``.repair.tmp`` 被占用时反复撞上同一个文件；
    - replace 带退避重试，扛住杀软扫描/另一进程短暂占用；
    - 清理临时文件失败不掩盖真正的写盘结果（残留 tmp 由下次唯一名绕开）。
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = path.with_name(f"{path.name}.{os.getpid()}.{time.time_ns()}.repair.tmp")
    try:
        with tmp_path.open("w", encoding="utf-8") as stream:
            json.dump(payload, stream, ensure_ascii=False, indent=2)
            stream.flush()
            os.fsync(stream.fileno())
        _replace_with_retry(tmp_path, path)
    finally:
        try:
            tmp_path.unlink(missing_ok=True)
        except OSError:
            pass


def _default_state_path() -> Path:
    from storage import path_context

    return Path(path_context.DATA_DIR) / REPAIR_STATE_NAME


def load_repair_state(state_path: Path | None = None) -> dict[str, Any]:
    path = Path(state_path) if state_path is not None else _default_state_path()
    try:
        raw = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return {"revision": 0, "courses": {}}
    if not isinstance(raw, dict):
        return {"revision": 0, "courses": {}}
    if not isinstance(raw.get("courses"), dict):
        raw["courses"] = {}
    return raw


def save_repair_state(state: dict[str, Any], state_path: Path | None = None) -> Path:
    path = Path(state_path) if state_path is not None else _default_state_path()
    _write_json_atomic(path, state)
    return path


def _course_revision(state: dict[str, Any], course_key: str) -> int:
    entry = (state.get("courses") or {}).get(course_key)
    if not isinstance(entry, dict):
        return 0
    return _as_int(entry.get("revision"))


def _mark_course_repaired(state: dict[str, Any], course_key: str, report: dict[str, Any]) -> None:
    courses = state.setdefault("courses", {})
    if not isinstance(courses, dict):
        courses = {}
        state["courses"] = courses
    courses[course_key] = {
        "revision": DATA_REPAIR_REVISION,
        "repaired_at": datetime.now().isoformat(timespec="seconds"),
        "items_changed": _as_int(report.get("items_changed")),
    }
    state["revision"] = DATA_REPAIR_REVISION


def course_needs_repair(course_key: str, *, state_path: Path | None = None) -> bool:
    """这门课这一版是否还没修过（course_view 若坚持挂闸门就用它）。"""
    return _course_revision(load_repair_state(state_path), str(course_key)) < DATA_REPAIR_REVISION


def mark_course_repaired(
    course_key: str, *, items_changed: int = 0, state_path: Path | None = None
) -> Path:
    state = load_repair_state(state_path)
    _mark_course_repaired(state, str(course_key), {"items_changed": items_changed})
    return save_repair_state(state, state_path)


def patch_progress_file(progress_path: Path, report: dict[str, Any], *, dry_run: bool = False) -> dict[str, Any]:
    """把报告里的度量修复回写到磁盘上的 progress。

    **不能换成 ``progress_io.save_progress``**：那边合并时对度量键取 ``max()``，
    磁盘里的旧值（1200）会把刚修好的 41 抬回去。这里只按 ``video_id`` +
    ``session_id`` 精确改那几个键，其余字段一个都不碰。

    ``summary_overrides``（P10，2026-12-03）：无会话的卡没有会话可改，
    只能直接改 ``watch_summary``。同一次锁内写盘里顺带改掉，调用方不要
    另起一把锁去写同一份文件——``flock`` 下同一进程两次加锁会自己卡死
    自己（10 秒超时）。格式：``{"course_key": ..., "summary_overrides":
    [{"video_id": ..., "summary": {...}}]}``。
    """
    progress_path = Path(progress_path)
    if not report.get("courses") or not progress_path.exists():
        return {"ok": True, "patched_items": 0}
    if dry_run:
        return {"ok": True, "dry_run": True, "patched_items": sum(
            len(c.get("changes") or []) + len(c.get("summary_overrides") or [])
            for c in report["courses"]
        )}

    patched = 0
    with exclusive_file_lock(progress_path):
        try:
            payload = json.loads(progress_path.read_text(encoding="utf-8-sig"))
        except (OSError, ValueError) as exc:
            return {"ok": False, "reason": "progress_unreadable", "error": str(exc)}
        if not isinstance(payload, dict) or not isinstance(payload.get("courses"), dict):
            return {"ok": False, "reason": "progress_not_object"}
        for course_report in report["courses"]:
            course = payload["courses"].get(course_report.get("course_key"))
            if not isinstance(course, dict):
                continue
            items = course.get("items") if isinstance(course.get("items"), dict) else {}
            for change in course_report.get("changes") or []:
                item = items.get(change.get("video_id"))
                if not isinstance(item, dict):
                    continue
                sessions = item.get("watch_sessions")
                if not isinstance(sessions, dict):
                    continue
                touched = False
                for plan in change.get("sessions") or []:
                    session = sessions.get(plan.get("session_id"))
                    if not isinstance(session, dict):
                        continue
                    session["duration_seconds"] = plan["after"]["duration_seconds"]
                    for key in POSITION_KEYS:
                        session[key] = plan["after"][key]
                    touched = True
                if touched:
                    item["watch_summary"] = progress_io.compute_watch_summary(item)
                    patched += 1
            # 无会话卡的 summary 单改（P10）：只在调用方确认会话里没有更大脏值
            # 时才传进来；这里只写点名的 summary，不重算（没有会话可算）。
            for override in course_report.get("summary_overrides") or []:
                item = items.get(override.get("video_id"))
                if not isinstance(item, dict):
                    continue
                summary = override.get("summary")
                if not isinstance(summary, dict):
                    continue
                item["watch_summary"] = dict(summary)
                patched += 1
        if patched:
            proxy = progress_path.with_name(f"{progress_path.name}.pre-repair-v{DATA_REPAIR_REVISION}.bak")
            try:
                shutil.copy2(progress_path, proxy)
            except OSError:
                pass
            _write_json_atomic(progress_path, payload)
            # P2：落盘成功后记审计日志（操作人、来源、前后值、依据）。
            for course_report in report.get("courses") or []:
                _audit_repair_events(
                    source="repair_durations.patch_progress_file",
                    course_key=str(course_report.get("course_key") or ""),
                    changes=list(course_report.get("changes") or []),
                    progress_path=progress_path,
                )
    return {"ok": True, "patched_items": patched}


def repair_course_watch_durations(
    course: dict[str, Any],
    task_config: dict[str, Any],
    *,
    course_key: str = "",
    progress_path: Path | None = None,
    state_path: Path | None = None,
    dry_run: bool = False,
) -> dict[str, Any]:
    """运行时自愈入口：修内存里的课程卡，并把度量字段同步到磁盘。

    返回 ``{"changed": bool, "report": {...}}``；``changed`` 为真表示调用方应把
    这门课标记成需要保存。

    **时序**：必须在 ``recover_watch_state_from_log`` 之后跑。``watch_log.json``
    里还留着旧的 1200 秒事件，恢复逻辑按 ``max()`` 合并，先修后恢复会被抬回去。
    ``course_view`` 是逐卡循环里恢复的，所以它用 :func:`repair_item_watch_durations`
    + :func:`patch_course_changes`，不用这个批量入口。
    """
    key = str(course_key or course.get("content_key") or course.get("markdown_path") or "").strip()
    by_url = declared_seconds_by_url(task_config)
    if not by_url:
        return {"changed": False, "report": {"reason": "config_without_declared_duration"}}
    state = load_repair_state(state_path)
    if key and _course_revision(state, key) >= DATA_REPAIR_REVISION:
        return {"changed": False, "report": {"reason": "already_repaired", "revision": DATA_REPAIR_REVISION}}

    report = repair_progress({"courses": {key or "course": course}}, by_url, dry_run=dry_run)
    course_report = report["courses"][0] if report["courses"] else {}
    if not course_report or not course_report.get("items_matched"):
        return {"changed": False, "report": {"reason": "no_matching_items", "report": course_report}}
    changed = bool(course_report.get("items_changed"))
    if changed and not dry_run:
        patch_report = {
            "revision": DATA_REPAIR_REVISION,
            "courses": [dict(course_report, course_key=key or "course")],
        }
        if progress_path is not None:
            patch_progress_file(progress_path, patch_report)
    if not dry_run:
        _mark_course_repaired(state, key or "course", course_report)
        save_repair_state(state, state_path)
    return {"changed": changed, "report": course_report}


def repair_progress_file(
    progress_path: Path,
    config_path: Path,
    *,
    course_key: str = "",
    state_path: Path | None = None,
    dry_run: bool = False,
    force: bool = False,
) -> dict[str, Any]:
    """一次性修复：读 progress + 读配置 → 修复 → 备份 → 落盘 → 记闸门。"""
    progress_path = Path(progress_path)
    config_path = Path(config_path)
    try:
        task_config = json.loads(config_path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError) as exc:
        return {"ok": False, "reason": "config_unreadable", "error": str(exc)}
    by_url = declared_seconds_by_url(task_config if isinstance(task_config, dict) else {})
    if not by_url:
        return {"ok": False, "reason": "config_without_declared_duration", "config": str(config_path)}
    try:
        progress = json.loads(progress_path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError) as exc:
        return {"ok": False, "reason": "progress_unreadable", "error": str(exc)}
    if not isinstance(progress, dict) or not isinstance(progress.get("courses"), dict):
        return {"ok": False, "reason": "progress_not_object"}

    state = load_repair_state(state_path)
    keys = [course_key] if course_key else list(progress["courses"].keys())
    pending: list[str] = []
    skipped: list[dict[str, Any]] = []
    for key in keys:
        if not force and _course_revision(state, str(key)) >= DATA_REPAIR_REVISION:
            skipped.append({"course_key": str(key), "reason": "already_repaired"})
            continue
        pending.append(str(key))
    if not pending:
        return {"ok": True, "skipped": skipped, "items_changed": 0, "note": "全部课程已修过"}

    report = repair_progress(progress, by_url, course_keys=pending, dry_run=dry_run)
    report["skipped_courses"] = skipped
    report["config"] = str(config_path)
    report["progress"] = str(progress_path)
    if dry_run:
        return {"ok": True, "dry_run": True, **report}

    if report["items_changed"]:
        backup = progress_path.with_name(f"{progress_path.name}.pre-repair-v{DATA_REPAIR_REVISION}.bak")
        try:
            shutil.copy2(progress_path, backup)
        except OSError as exc:
            return {"ok": False, "reason": "backup_failed", "error": str(exc), **report}
        report["backup"] = str(backup)
        _write_json_atomic(progress_path, progress)
        # P2：落盘成功后记审计日志（操作人、来源、前后值、依据）。
        for course_report in report.get("courses") or []:
            _audit_repair_events(
                source="repair_durations.repair_progress_file",
                course_key=str(course_report.get("course_key") or ""),
                changes=list(course_report.get("changes") or []),
                progress_path=progress_path,
            )

    for course_report in report["courses"]:
        if course_report.get("items_matched"):
            _mark_course_repaired(state, course_report["course_key"], course_report)
    report["state"] = str(save_repair_state(state, state_path))
    return {"ok": True, **report}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="把学习记录里的观看分母修回 md 声明的真实时长")
    parser.add_argument("--progress", help="learning_progress.json 路径（默认取 user_data/data）")
    parser.add_argument("--config", required=True, help="这门课的 task_config.json")
    parser.add_argument("--course-key", default="", help="只修指定课程（默认全部对得上的课程）")
    parser.add_argument("--state", default="", help="闸门状态文件（默认 user_data/data/data_repair_state.json）")
    parser.add_argument("--dry-run", action="store_true", help="只输出会改什么，不写盘")
    parser.add_argument("--force", action="store_true", help="忽略闸门再跑一遍（幂等性自检用）")
    parser.add_argument("--json", default="", help="把完整报告写到这个路径")
    args = parser.parse_args(argv)

    progress_path = Path(args.progress) if args.progress else Path(_default_progress_path())
    result = repair_progress_file(
        progress_path,
        Path(args.config),
        course_key=args.course_key,
        state_path=Path(args.state) if args.state else None,
        dry_run=args.dry_run,
        force=args.force,
    )
    summary = {
        "ok": result.get("ok"),
        "dry_run": bool(result.get("dry_run")),
        "items_changed": result.get("items_changed", 0),
        "courses": [
            {
                "course_key": course.get("course_key"),
                "items_scanned": course.get("items_scanned"),
                "items_matched": course.get("items_matched"),
                "items_changed": course.get("items_changed"),
            }
            for course in result.get("courses", [])
        ],
        "skipped_courses": result.get("skipped_courses", []),
        "backup": result.get("backup"),
        "reason": result.get("reason"),
    }
    if args.json:
        Path(args.json).write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0 if result.get("ok") else 1


def _default_progress_path() -> Path:
    from storage import path_context

    return Path(path_context.DATA_DIR) / "learning_progress.json"


if __name__ == "__main__":
    sys.exit(main())
