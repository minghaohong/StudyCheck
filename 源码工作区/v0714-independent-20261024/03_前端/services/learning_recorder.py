# -*- coding: utf-8 -*-
"""SC-14 学习记录器：客户端本地 jsonl 事件写入器（带 prev_hash 链）。

落点：``user_data/data/records/{student_id}/{YYYY-MM-DD}.jsonl``（与
``telemetry_sink`` 的数据目录口径一致：``path_context.DATA_DIR`` 下），按日分文件。
每一行是一条学习事件，带链式哈希：首行 ``prev_hash`` 为 64 个 ``0``，
之后每行 ``prev_hash`` 等于上一行的 ``hash``；``hash`` 是对本行除 ``hash``
字段外全部内容做 canonical JSON 后取 sha256。手改任意一行后，
``learning_recorder_verify.py`` 会报告"第 N 行链断裂"。

事件类型（与服务端 ``telemetry.models.ClientEvent.EventType`` 同步，
六种，见 ``02_后端/docs/learning-record.md``）：
``learning_heartbeat`` / ``video_start`` / ``video_end`` / ``submit`` /
``page_stay`` / ``paste``。

约束（SC-14-4 / SC-14-5）：
- 同一视频 5 秒合并窗口：同一 ``video_key`` 的心跳若与文件末行心跳
  间隔在 5 秒内，合并进末行（``merged_count`` +1、``interval_seconds``
  累加），不另起一行；只改尾行，链不断。
- 单日 2MB 封顶：写满后停写，并在同目录写 ``{日期}.capped`` 标记文件；
  次日新文件链重新起头。
- 隐私：作答正文、截屏、按键内容一律不落盘（见 ``sanitize_payload``）；
  ``paste`` 只记发生，不记内容。

本模块只依赖标准库与 ``storage.path_context``（与 telemetry_sink 同款
try/except 兜底），不 import telemetry_sink，避免循环引用。服务端上报
走 ``services.telemetry_sink.report_learning_event``，它先调本模块写
jsonl，再把同一事件（未合并的原始事件）进 pending 队列补传服务端；
jsonl 是合并后的审计副本，服务端是完整事件流，两者计数可以不同，
MD 统计以服务端事件为准（见用户说明）。
"""
from __future__ import annotations

import hashlib
import json
import os
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

try:
    from storage import path_context
except Exception:  # 独立脚本场景
    path_context = None  # type: ignore

LEARNING_EVENT_TYPES = (
    "learning_heartbeat",
    "video_start",
    "video_end",
    "submit",
    "page_stay",
    "paste",
)

MERGE_WINDOW_SECONDS = 5.0
DAILY_MAX_BYTES = 2 * 1024 * 1024
GENESIS_PREV_HASH = "0" * 64

# 隐私：这些键一律不落盘（精确键名 + 子串规则）。
_FORBIDDEN_EXACT_KEYS = {
    "answer_body",
    "answer_text",
    "response_text",
    "answer",
    "screenshot",
    "screenshot_base64",
    "image_base64",
    "keystrokes",
    "key_log",
    "typed_text",
    "password",
    "token",
    "api_key",
    "secret",
    "content",
    "text",
}
_FORBIDDEN_SUBSTRINGS = ("answer", "screenshot", "keystroke", "password", "token", "secret")


def _is_forbidden_key(key: str) -> bool:
    lowered = str(key).lower()
    if lowered in _FORBIDDEN_EXACT_KEYS:
        return True
    return any(part in lowered for part in _FORBIDDEN_SUBSTRINGS)


def sanitize_payload(event_type: str, payload: dict[str, Any] | None) -> dict[str, Any]:
    """隐私过滤：paste 只留发生标记；其余事件丢掉禁记键，只留白名单外可记的定位字段。"""
    if event_type == "paste":
        return {"occurred": True}
    source = payload or {}
    out: dict[str, Any] = {}
    for key, value in source.items():
        if _is_forbidden_key(key):
            continue
        if isinstance(value, str):
            out[key] = value[:500]
        else:
            out[key] = value
    return out


def _canonical(record: dict[str, Any]) -> str:
    return json.dumps(record, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _line_hash(record: dict[str, Any]) -> str:
    """行哈希：除 hash 字段外全部内容 canonical JSON 的 sha256。"""
    body = {key: value for key, value in record.items() if key != "hash"}
    return hashlib.sha256(_canonical(body).encode("utf-8")).hexdigest()


def _data_dir() -> Path:
    if path_context is not None:
        return Path(path_context.DATA_DIR)
    override = os.environ.get("STUDYCHECK_USER_DATA_DIR", "").strip()
    return Path(override) if override else Path("user_data").resolve(strict=False)


def _machine_id(data_dir: Path) -> str:
    """匿名机器 ID：与 telemetry_sink 共用同一落盘文件。"""
    target = data_dir / "machine_id.txt"
    try:
        if target.exists():
            value = target.read_text(encoding="utf-8").strip()
            if value:
                return value
        value = uuid.uuid4().hex
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(value, encoding="utf-8")
        return value
    except Exception:
        return ""


def video_key_of(payload: dict[str, Any]) -> str:
    """视频标识：payload video_key 优先，否则 bvid:p，否则空。"""
    if payload.get("video_key"):
        return str(payload["video_key"])
    bvid = str(payload.get("bvid") or "")
    if bvid:
        return f"{bvid}:{payload.get('p', '')}"
    return ""


class LearningRecorder:
    """按日写 jsonl 的学习事件写入器（一个实例管一个学生）。"""

    def __init__(
        self,
        student_id: str = "anonymous",
        *,
        base_dir: Path | None = None,
        machine_id: str | None = None,
        app_version: str = "",
    ):
        self.student_id = str(student_id or "anonymous")
        self.base_dir = Path(base_dir) if base_dir is not None else _data_dir() / "records"
        self._machine_id = machine_id if machine_id is not None else _machine_id(_data_dir())
        self.app_version = app_version

    def file_path(self, day: str) -> Path:
        return self.base_dir / self.student_id / f"{day}.jsonl"

    def capped_marker_path(self, day: str) -> Path:
        return self.base_dir / self.student_id / f"{day}.capped"

    def is_capped(self, day: str) -> bool:
        return self.capped_marker_path(day).exists()

    def _read_lines(self, path: Path) -> list[dict[str, Any]]:
        if not path.exists():
            return []
        rows: list[dict[str, Any]] = []
        for line in path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                rows.append(json.loads(line))
            except ValueError:
                rows.append({"_unparsable": line})
        return rows

    def _write_lines(self, path: Path, rows: list[dict[str, Any]]) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        text = "".join(_canonical(row) + "\n" for row in rows)
        path.write_text(text, encoding="utf-8")

    def write(
        self,
        event_type: str,
        payload: dict[str, Any] | None = None,
        *,
        assignment_id: str = "",
        at: datetime | None = None,
        dedup_key: str | None = None,
    ) -> dict[str, Any] | None:
        """写一条事件。返回落盘记录（含 status）；已封顶返回 capped 记录，不写。"""
        if event_type not in LEARNING_EVENT_TYPES:
            raise ValueError(f"invalid learning event_type: {event_type}")
        now = at or datetime.now(timezone.utc)
        if now.tzinfo is None:
            now = now.replace(tzinfo=timezone.utc)
        day = now.strftime("%Y-%m-%d")
        path = self.file_path(day)
        if self.is_capped(day):
            return {"status": "capped", "event_type": event_type, "day": day}
        clean = sanitize_payload(event_type, payload)
        rows = self._read_lines(path)
        # 5 秒合并窗口：只合尾行心跳（同视频、间隔 <= 5 秒），链不断。
        if event_type == "learning_heartbeat" and rows and isinstance(rows[-1], dict):
            last = rows[-1]
            if last.get("event_type") == "learning_heartbeat":
                try:
                    last_at = datetime.fromisoformat(str(last["client_event_at"]).replace("Z", "+00:00"))
                except ValueError:
                    last_at = None
                if (
                    last_at is not None
                    and video_key_of(last.get("payload") or {}) == video_key_of(clean)
                    and video_key_of(clean)
                    and 0 <= (now - last_at).total_seconds() <= MERGE_WINDOW_SECONDS
                ):
                    merged = dict(last)
                    merged_payload = dict(last.get("payload") or {})
                    merged_payload["merged_count"] = int(merged_payload.get("merged_count", 1)) + 1
                    merged_payload["interval_seconds"] = float(merged_payload.get("interval_seconds", 0)) + float(
                        clean.get("interval_seconds", 0)
                    )
                    merged["payload"] = merged_payload
                    merged["client_event_at"] = now.isoformat()
                    merged["hash"] = _line_hash(merged)
                    rows[-1] = merged
                    self._write_lines(path, rows)
                    return {**merged, "status": "merged"}
        prev_hash = rows[-1].get("hash", GENESIS_PREV_HASH) if rows else GENESIS_PREV_HASH
        record: dict[str, Any] = {
            "seq": len(rows) + 1,
            "event_type": event_type,
            "student_id": self.student_id,
            "machine_id": self._machine_id,
            "assignment_id": str(assignment_id or ""),
            "app_version": self.app_version,
            "client_event_at": now.isoformat(),
            "payload": clean,
            "dedup_key": dedup_key or uuid.uuid4().hex,
            "prev_hash": prev_hash,
        }
        record["hash"] = _line_hash(record)
        line = (_canonical(record) + "\n").encode("utf-8")
        current_size = path.stat().st_size if path.exists() else 0
        if current_size + len(line) > DAILY_MAX_BYTES:
            marker = self.capped_marker_path(day)
            try:
                marker.parent.mkdir(parents=True, exist_ok=True)
                marker.write_text(
                    json.dumps(
                        {"day": day, "reason": "daily_2mb_cap", "status": "capped"},
                        ensure_ascii=False,
                    ),
                    encoding="utf-8",
                )
            except Exception:
                pass
            return {"status": "capped", "event_type": event_type, "day": day}
        path.parent.mkdir(parents=True, exist_ok=True)
        with open(path, "ab") as handle:
            handle.write(line)
        return {**record, "status": "written"}


_DEFAULT_RECORDERS: dict[tuple[str, str], LearningRecorder] = {}


def get_recorder(student_id: str = "anonymous") -> LearningRecorder:
    """模块级默认写入器（按 data_dir + 学生缓存，合并窗口跨调用生效）。"""
    key = (str(_data_dir()), str(student_id or "anonymous"))
    recorder = _DEFAULT_RECORDERS.get(key)
    if recorder is None:
        recorder = LearningRecorder(student_id)
        _DEFAULT_RECORDERS[key] = recorder
    return recorder


def write_learning_event(
    event_type: str,
    payload: dict[str, Any] | None = None,
    *,
    student_id: str = "anonymous",
    assignment_id: str = "",
    at: datetime | None = None,
) -> dict[str, Any] | None:
    """模块级写事件入口（telemetry_sink.report_learning_event 调这个）。"""
    return get_recorder(student_id).write(
        event_type, payload, assignment_id=assignment_id, at=at
    )


__all__ = [
    "DAILY_MAX_BYTES",
    "GENESIS_PREV_HASH",
    "LEARNING_EVENT_TYPES",
    "MERGE_WINDOW_SECONDS",
    "LearningRecorder",
    "get_recorder",
    "sanitize_payload",
    "video_key_of",
    "write_learning_event",
]
