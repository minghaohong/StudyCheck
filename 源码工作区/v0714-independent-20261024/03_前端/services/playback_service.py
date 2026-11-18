from __future__ import annotations

import html
import hashlib
import json
import mimetypes
import re
import time
import uuid
from datetime import datetime
from email import utils as email_utils
from http import HTTPStatus
from pathlib import Path
from typing import Any, Callable

from storage import path_context, runtime_utils


SESSION_TTL_SECONDS = 7 * 24 * 60 * 60
SESSION_LIMIT = 200
LEARNING_SESSION_SECONDS = 20 * 60
MIN_ANSWER_WINDOW_MINUTES = 5
MAX_ANSWER_WINDOW_MINUTES = 180


LogCallback = Callable[[str], None]


def window_is_stale(item: dict[str, Any], now: float) -> bool:
    """判断一条作答窗口是不是「上一个自然日遗留」的。

    同一天内的窗口一律按最早一次算，重播不得延长——这条不许松。但学生昨天看完
    视频、没来得及写完，今天回来时旧窗口早已过期，如果还按旧窗口算，他会一打开
    就被告知「窗口已结束」，连重看视频都解不开，只能等老师批。这类跨天的旧窗口
    不再参与计时：学生今天重新看完视频，就按今天重新开一次窗口。
    """
    if not isinstance(item, dict):
        return False
    raw = item.get("learning_session_expires_at")
    if raw in (None, ""):
        raw = item.get("expires_at")
    try:
        expires_at = float(raw)
    except (TypeError, ValueError):
        return False
    if expires_at <= 0 or expires_at > now:
        return False
    try:
        return datetime.fromtimestamp(expires_at).date() < datetime.fromtimestamp(now).date()
    except (OSError, OverflowError, ValueError):
        return False


def markdown_sha256(markdown_path: str | Path) -> str:
    try:
        return hashlib.sha256(Path(markdown_path).read_bytes()).hexdigest()
    except (OSError, TypeError, ValueError):
        return ""


def cloud_answer_windows_path() -> Path:
    return path_context.DATA_DIR / "cloud_answer_windows.json"


def cloud_identity_key(student_name: str, school_name: str, recovery_code: str) -> str:
    values = (school_name.strip().casefold(), student_name.strip().casefold(), recovery_code.strip().upper())
    if not all(values):
        return ""
    return hashlib.sha256("\n".join(values).encode("utf-8")).hexdigest()


def cloud_answer_window(markdown_path: str | Path, video_id: str) -> dict[str, Any] | None:
    md_sha = markdown_sha256(markdown_path)
    if not md_sha or not video_id:
        return None
    try:
        payload = json.loads(cloud_answer_windows_path().read_text(encoding="utf-8"))
        ui_state = json.loads(path_context.UI_STATE_PATH.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(payload, dict) or not isinstance(ui_state, dict):
        return None
    identity = cloud_identity_key(str(ui_state.get("student_name") or ""),
                                  str(ui_state.get("school_name") or ""),
                                  str(ui_state.get("cloud_recovery_code") or ""))
    if not identity or payload.get("identity_key") != identity:
        return None
    windows = payload.get("answer_windows") if isinstance(payload, dict) else None
    if not isinstance(windows, list):
        return None
    matches = [item for item in windows if isinstance(item, dict) and item.get("markdown_sha256") == md_sha
               and str(item.get("video_id") or "") == str(video_id)]
    if not matches:
        return None
    try:
        return min(matches, key=lambda item: float(item.get("started_at") or 0))
    except (TypeError, ValueError):
        return None


def answer_window_seconds(markdown_path: str | Path | None) -> int:
    """从老师 MD 读取作答时限，未声明时默认 20 分钟。

    只识别带明确字段名的配置，避免把“视频时长 40 分钟”误当作答时限。
    支持：作答时限/作业限时/答题时间/作答窗口，以及 answer_window_minutes。
    """
    if not markdown_path:
        return LEARNING_SESSION_SECONDS
    try:
        text = runtime_utils.read_text_smart(Path(markdown_path))
    except Exception:
        return LEARNING_SESSION_SECONDS
    patterns = (
        r"(?im)^\s*(?:[-*+]\s*)?(?:\*{0,2})?(?:作答时限|作业限时|答题时间|作答窗口)(?:\*{0,2})?\s*[:：=]\s*(\d{1,3})\s*分钟",
        r"(?im)^\s*answer_window_minutes\s*[:=]\s*(\d{1,3})\s*$",
    )
    for pattern in patterns:
        match = re.search(pattern, text)
        if not match:
            continue
        minutes = int(match.group(1))
        if MIN_ANSWER_WINDOW_MINUTES <= minutes <= MAX_ANSWER_WINDOW_MINUTES:
            return minutes * 60
    return LEARNING_SESSION_SECONDS


def answer_window_label(seconds: Any) -> str:
    try:
        value = max(1, int(float(seconds)))
    except (TypeError, ValueError):
        value = LEARNING_SESSION_SECONDS
    if value % 60 == 0:
        return f"{value // 60}分钟"
    return f"{value}秒"


def answer_window_state(
    sessions_path: Path | str | None,
    markdown_path: str | Path | None,
    day_key: str = "",
    *,
    video_id: str = "",
    now: float | None = None,
) -> dict[str, Any]:
    """返回单个视频作业的绝对作答窗口状态。

    窗口口径只有一份：``playback_sessions.json`` 里同 (md, video_id) 最早那条
    带 ``learning_session_expires_at`` 的记录。播放页、主界面倒计时和自查门禁
    都读这里，避免出现「播放页说还有 12 分钟、主界面说没限时」的两套说法。

    窗口在**视频核验完成后**才创建（见 ``PlaybackController.complete_video``），
    所以 ``enabled=False`` 表示「还没核验」，不是「没有限时」。
    """
    state: dict[str, Any] = {
        "enabled": False,
        "frozen": False,
        "started_at": 0.0,
        "expires_at": 0.0,
        "duration_seconds": 0,
        "remaining_seconds": 0,
        "remaining_text": "",
        "duration_label": "",
        "frozen_text": "",
        "reopenable": False,
        # v2 补时：批准 ≠ 开始计时，needs_activation 时页面要出现「开始补时」。
        "grant_state": "none",
        "needs_activation": False,
        "pickup_expires_at": 0.0,
        "pending_window_seconds": 0,
    }
    if not markdown_path:
        return state
    payload: Any = {}
    if sessions_path:
        try:
            payload = json.loads(Path(sessions_path).read_text(encoding="utf-8"))
        except (OSError, ValueError, TypeError):
            pass
    sessions = payload.get("sessions") if isinstance(payload, dict) else None
    if not isinstance(sessions, dict):
        sessions = {}
    expected = str(Path(str(markdown_path)).resolve(strict=False))
    wanted_day = str(day_key or "").strip()
    wanted_video = str(video_id or "").strip()
    # 按视频 ID 过滤；同一学习日的其他视频不得共用这段时间。
    matches: list[tuple[float, dict[str, Any]]] = []
    for item in sessions.values():
        if not isinstance(item, dict):
            continue
        if str(Path(str(item.get("markdown_path") or "")).resolve(strict=False)) != expected:
            continue
        if wanted_day and str(item.get("day_key") or "").strip() != wanted_day:
            continue
        if wanted_video and str(item.get("video_id") or "").strip() != wanted_video:
            continue
        if item.get("learning_session_expires_at") in (None, ""):
            continue
        try:
            expires_at = float(item["learning_session_expires_at"])
        except (TypeError, ValueError):
            continue
        try:
            started_at = float(item.get("learning_session_started_at") or 0)
        except (TypeError, ValueError):
            started_at = 0.0
        matches.append((started_at or expires_at, {**item, "learning_session_started_at": started_at,
                                                   "learning_session_expires_at": expires_at}))
    if wanted_video:
        remote = cloud_answer_window(markdown_path, wanted_video)
        if remote:
            matches.append((float(remote["started_at"]), {
                "learning_session_started_at": float(remote["started_at"]),
                "learning_session_expires_at": float(remote["expires_at"]),
                "learning_session_duration_seconds": float(remote["expires_at"]) - float(remote["started_at"]),
            }))
    current = time.time() if now is None else float(now)
    def apply_teacher_grant() -> dict[str, Any]:
        from services import resubmit_gate

        target = {"markdown_path": str(markdown_path), "video_id": wanted_video, "day_key": wanted_day}
        context = resubmit_gate.current_context()
        grant = resubmit_gate.active_grant(target, context, now=current)
        if grant:
            remaining = max(0, int(round(float(grant["expires_at"]) - current)))
            state.update({
                "enabled": True, "frozen": False, "granted": True,
                "grant_state": "active",
                "started_at": float(grant["started_at"]),
                "expires_at": float(grant["expires_at"]),
                "duration_seconds": int(grant["duration_seconds"]),
                "remaining_seconds": remaining,
                "duration_label": answer_window_label(grant["duration_seconds"]),
                "remaining_text": f"老师已放行，补交剩余 {remaining // 60} 分 {remaining % 60:02d} 秒",
                "frozen_text": "老师放行的补交窗口已结束，如需再补做请重新申请。",
                "request_id": grant["request_id"],
                "window_index": grant["window_index"],
            })
        elif resubmit_gate.latest_grant(target, context):
            if not state["enabled"]:
                state.update({"enabled": True, "frozen": True})
            state["can_request_again"] = True
            state["frozen_text"] = "老师放行的补交窗口已结束，如需再补做请重新申请。"
        else:
            # 已批准但还没领取：页面要给「开始补时」按钮，而不是干等或假报放行。
            pending = resubmit_gate.pending_grant(target, context)
            if pending:
                state.update({
                    "enabled": True, "frozen": True, "granted": False,
                    "grant_state": "pending_pickup", "needs_activation": True,
                    "pending_window_seconds": int(pending.get("window_seconds") or 0),
                    "pickup_expires_at": float(pending.get("grant_pickup_expires_at") or 0),
                    "duration_label": answer_window_label(pending.get("window_seconds")),
                    "frozen_text": "老师已批准补时，点「开始补时」后才开始计时。",
                    "request_id": pending.get("request_id"),
                    "window_index": pending.get("window_index"),
                })
        return state

    if not matches:
        return apply_teacher_grant()
    # 只要今天已经开过窗口，就只按今天的算；全是隔天的旧窗口时按原样（冻结）展示。
    # v0.9.9 纠正：隔天旧窗口**不再自动重开**。单视频限时是已批准规则，续时只能
    # 由教师批准；页面可访问性与「不自动续时」是两件事，不能靠自动发窗口解决前者。
    fresh = [pair for pair in matches if not window_is_stale(pair[1], current)]
    if fresh:
        matches = fresh
    # 同一视频取最早一次开启记录，重播、重启或换机都不能延长作答时间。
    _started, first = min(matches, key=lambda pair: pair[0])
    try:
        duration = int(float(first.get("learning_session_duration_seconds") or LEARNING_SESSION_SECONDS))
    except (TypeError, ValueError):
        duration = LEARNING_SESSION_SECONDS
    expires_at = float(first["learning_session_expires_at"])
    remaining = max(0, int(round(expires_at - current)))
    label = answer_window_label(duration)
    state.update(
        {
            "enabled": True,
            "frozen": remaining <= 0,
            "started_at": float(first.get("learning_session_started_at") or 0.0),
            "expires_at": expires_at,
            "duration_seconds": duration,
            "remaining_seconds": remaining,
            "duration_label": label,
            "remaining_text": f"作答剩余 {remaining // 60} 分 {remaining % 60:02d} 秒",
            # 20 分钟只冻结「作答/保存」，不冻结提交：已保存的内容照常可以自查提交，
            # 否则多视频场景下先看完的视频必然超时，整份作业都交不上去。
            "frozen_text": (
                f"本视频的{label}作答窗口已结束，答案和附件已冻结（不能继续修改）；"
                "已保存的内容不受影响，仍可正常提交与参加自查。"
                "要补写请申请老师放行，批准后本页会自动刷新。"
            ),
            # 隔天旧窗口仍是「过期」而不是「可重开」：续时只能走教师审批。
            "reopenable": False,
            "window_index": 1,
        }
    )
    return apply_teacher_grant()


def expired_player_html(message: str) -> str:
    return f"""<!doctype html>
<html lang="zh-CN">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>播放页已过期</title>
  <style>
    body {{
      margin: 0;
      min-height: 100vh;
      display: grid;
      place-items: center;
      font-family: "Microsoft YaHei", "PingFang SC", sans-serif;
      background: linear-gradient(135deg, #f8fafc 0%, #eaf4ff 100%);
      color: #172033;
    }}
    .box {{
      width: min(560px, calc(100vw - 32px));
      background: #ffffff;
      border: 1px solid #dbe5f0;
      border-radius: 20px;
      padding: 28px;
      box-shadow: 0 24px 70px rgba(22, 59, 92, .14);
    }}
    h1 {{ margin: 0 0 12px; font-size: 24px; }}
    p {{ margin: 0; line-height: 1.8; color: #475569; }}
  </style>
</head>
<body>
  <section class="box">
    <h1>播放页已过期</h1>
    <p>{html.escape(message)}</p>
  </section>
</body>
</html>"""


def _parse_range_header(range_header: str, total_size: int) -> tuple[str, int, int]:
    """解析单段 Range 头，返回 (kind, start, end)。

    kind：
    - "none"：没有可用的 Range（缺头、多段），按 200 返回整片；
    - "ok"：可满足，按 206 返回 [start, end]；
    - "invalid"：语法错误，按 400 返回；
    - "unsatisfiable"：越界，按 416 + ``Content-Range: bytes */total`` 返回。

    ``bytes=-N`` 是**后缀** Range，语义是「末尾 N 字节」。早期实现把它当成
    ``bytes=0-N``，返回文件头却谎报 Content-Range，Chrome 读不到尾部的 moov，
    seek 直接卡死。
    """
    if not range_header.startswith("bytes="):
        return "none", 0, 0
    range_text = range_header.removeprefix("bytes=").split(",", 1)[0].strip()
    start_text, _, end_text = range_text.partition("-")
    start_text = start_text.strip()
    end_text = end_text.strip()
    if not start_text and not end_text:
        return "invalid", 0, 0
    try:
        if not start_text:
            suffix_len = int(end_text)
            if suffix_len <= 0:
                return "unsatisfiable", 0, 0
            return "ok", max(0, total_size - suffix_len), total_size - 1
        start = int(start_text)
        if start < 0:
            return "invalid", 0, 0
        if start >= total_size:
            return "unsatisfiable", 0, 0
        if end_text:
            end = int(end_text)
            if end < start:
                return "unsatisfiable", 0, 0
            end = min(total_size - 1, end)
        else:
            end = total_size - 1
        return "ok", start, end
    except ValueError:
        return "invalid", 0, 0


def send_video_file(handler: Any, path: Path) -> None:
    if not path.exists() or not path.is_file():
        # 不能用 handler.send_error(..., 中文)：BaseHTTPRequestHandler 会按 latin-1
        # 编码 reason，中文直接抛 UnicodeEncodeError，连接被掐断，前端只看到
        # 「Remote end closed connection without response」。这里自己回 UTF-8 JSON。
        body = json.dumps(
            {"ok": False, "error": "本地视频文件不存在，可能已被移动或删除，请重新下载后再播放。"},
            ensure_ascii=False,
        ).encode("utf-8")
        handler.send_response(HTTPStatus.NOT_FOUND)
        handler.send_header("Content-Type", "application/json; charset=utf-8")
        handler.send_header("Content-Length", str(len(body)))
        handler.end_headers()
        handler.wfile.write(body)
        return
    content_type = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
    stat = path.stat()
    file_size = stat.st_size
    # 播放页同一个视频会被反复 Range 请求：给出强校验缓存头，让 Chrome 复用
    # 已下载分段，不要每次 seek 都回源重读整个文件。
    etag = f'"{stat.st_mtime_ns}-{file_size}"'
    last_modified = email_utils.formatdate(stat.st_mtime, usegmt=True)
    range_header = handler.headers.get("Range", "")
    kind, start, end = _parse_range_header(range_header, file_size) if range_header else ("none", 0, file_size - 1)
    if kind == "invalid":
        body = json.dumps({"ok": False, "error": "Range 请求格式不正确。"}, ensure_ascii=False).encode("utf-8")
        handler.send_response(HTTPStatus.BAD_REQUEST)
        handler.send_header("Content-Type", "application/json; charset=utf-8")
        handler.send_header("Content-Length", str(len(body)))
        handler.end_headers()
        handler.wfile.write(body)
        return
    if kind == "unsatisfiable":
        # RFC 9110：Range 无法满足必须回 416，并给出真实总长；
        # 早期实现把 end 硬拉成 start 伪造 206，播放器拿到空段后以为流坏了。
        body = json.dumps({"ok": False, "error": "请求的视频片段超出文件范围。"}, ensure_ascii=False).encode("utf-8")
        handler.send_response(HTTPStatus.REQUESTED_RANGE_NOT_SATISFIABLE)
        handler.send_header("Content-Type", "application/json; charset=utf-8")
        handler.send_header("Content-Range", f"bytes */{file_size}")
        handler.send_header("Content-Length", str(len(body)))
        handler.end_headers()
        handler.wfile.write(body)
        return
    if kind == "none":
        start = 0
        end = file_size - 1
        status = HTTPStatus.OK
    else:
        status = HTTPStatus.PARTIAL_CONTENT
    length = max(0, end - start + 1)
    handler.send_response(status)
    handler.send_header("Content-Type", content_type)
    handler.send_header("Accept-Ranges", "bytes")
    handler.send_header("Content-Length", str(length))
    handler.send_header("ETag", etag)
    handler.send_header("Last-Modified", last_modified)
    handler.send_header("Cache-Control", "private, max-age=86400")
    if status == HTTPStatus.PARTIAL_CONTENT:
        handler.send_header("Content-Range", f"bytes {start}-{end}/{file_size}")
    handler.end_headers()
    if str(getattr(handler, "command", "GET")).upper() == "HEAD":
        return
    with path.open("rb") as file:
        file.seek(start)
        remaining = length
        while remaining > 0:
            chunk = file.read(min(1024 * 1024, remaining))
            if not chunk:
                break
            handler.wfile.write(chunk)
            remaining -= len(chunk)


class PlaybackSessionStore:
    def __init__(self, sessions_path: Path, log_callback: LogCallback | None = None) -> None:
        self.sessions_path = sessions_path
        self.log_callback = log_callback
        self.tokens: dict[str, dict[str, Any]] = {}

    def _log(self, message: str) -> None:
        if self.log_callback is not None:
            self.log_callback(message)

    def normalize_record(self, value: Any) -> dict[str, Any] | None:
        if not isinstance(value, dict):
            return None
        markdown_path = str(value.get("markdown_path") or "").strip()
        video_id = str(value.get("video_id") or "").strip()
        video_path = str(value.get("video_path") or "").strip()
        if not markdown_path or not video_id:
            return None
        record: dict[str, Any] = {
            "markdown_path": markdown_path,
            "video_id": video_id,
            "video_path": video_path,
            "title": str(value.get("title") or "学习视频"),
            "session_id": str(value.get("session_id") or uuid.uuid4().hex),
            "created_at": str(value.get("created_at") or runtime_utils.now_text()),
            "updated_at": str(value.get("updated_at") or runtime_utils.now_text()),
        }
        # G 板块：抖音在线播放（套壳监控）字段透传，保持旧记录兼容
        for key in (
            "online_stream_url", "source_url", "stream_source",
            "day_key", "day_label", "student_id", "assignment_key",
            "required_seconds", "authoritative_timer",
        ):
            if value.get(key) not in (None, ""):
                record[key] = str(value[key])
        if "online_mode" in value:
            # JSON 布尔值与旧缓存字符串都需正确恢复；bool("False") 会误开低监管计时。
            mode = value.get("online_mode")
            record["online_mode"] = mode is True or str(mode).strip().lower() in {"true", "1"}
        try:
            record["created_at_ts"] = float(value.get("created_at_ts") or time.time())
        except (TypeError, ValueError):
            record["created_at_ts"] = time.time()
        for key in ("learning_session_started_at", "learning_session_expires_at", "learning_session_duration_seconds"):
            if value.get(key) not in (None, ""):
                try:
                    record[key] = float(value[key])
                except (TypeError, ValueError):
                    pass
        return record

    def read_sessions(self, *, include_expired_windows: bool = False) -> dict[str, dict[str, Any]]:
        try:
            if not self.sessions_path.exists():
                return {}
            raw = json.loads(self.sessions_path.read_text(encoding="utf-8"))
            sessions = raw.get("sessions") if isinstance(raw, dict) else raw
            if not isinstance(sessions, dict):
                return {}
            now = time.time()
            result: dict[str, dict[str, Any]] = {}
            for token, value in sessions.items():
                if not isinstance(token, str) or len(token) < 16:
                    continue
                record = self.normalize_record(value)
                if record is None:
                    continue
                created_at_ts = float(record.get("created_at_ts") or now)
                expired = now - created_at_ts > SESSION_TTL_SECONDS
                if expired and not (include_expired_windows and record.get("learning_session_started_at")):
                    continue
                result[token] = record
            return result
        except Exception as exc:
            self._log(f"读取播放会话失败：{exc}")
            return {}

    def write_sessions(self) -> None:
        try:
            sessions = self.read_sessions(include_expired_windows=True)
            sessions.update(self.tokens)
            ordered = sorted(
                sessions.items(),
                key=lambda item: float(item[1].get("created_at_ts") or 0),
                reverse=True,
            )
            # 已开启的绝对窗口是防重置证据，不能按播放 token 的七天 TTL 或
            # 200 条最近记录上限丢弃；只裁剪没有窗口的临时播放会话。
            windows = [(token, record) for token, record in ordered if record.get("learning_session_started_at")]
            temporary = [(token, record) for token, record in ordered if not record.get("learning_session_started_at")]
            retained = windows + temporary[:SESSION_LIMIT]
            payload = {
                "schema_version": 1,
                "updated_at": runtime_utils.now_text(),
                "sessions": {token: record for token, record in retained},
            }
            self.sessions_path.parent.mkdir(parents=True, exist_ok=True)
            self.sessions_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        except Exception as exc:
            self._log(f"保存播放会话失败：{exc}")

    def remember(self, token: str, record: dict[str, Any]) -> None:
        now = time.time()
        record = dict(record)
        record.setdefault("created_at", runtime_utils.now_text())
        record.setdefault("created_at_ts", now)
        record["updated_at"] = runtime_utils.now_text()
        self.tokens[token] = record
        self.write_sessions()

    def create_learning_session(self, record: dict[str, Any], *, restart_if_expired: bool = False) -> dict[str, Any]:
        """视频观看核验后开启或复用该视频最早的绝对作答窗口。"""
        updated = dict(record)
        matching = []
        all_sessions = self.read_sessions(include_expired_windows=True)
        all_sessions.update(self.tokens)
        for existing in all_sessions.values():
            if (
                str(existing.get("markdown_path") or "") == str(record.get("markdown_path") or "")
                and str(existing.get("day_key") or "") == str(record.get("day_key") or "")
                and str(existing.get("video_id") or "") == str(record.get("video_id") or "")
                and existing.get("learning_session_started_at") not in (None, "")
            ):
                matching.append(existing)
        cloud = cloud_answer_window(str(record.get("markdown_path") or ""), str(record.get("video_id") or ""))
        if cloud:
            matching.append({
                "learning_session_started_at": float(cloud["started_at"]),
                "learning_session_expires_at": float(cloud["expires_at"]),
                "learning_session_duration_seconds": float(cloud["expires_at"]) - float(cloud["started_at"]),
            })
        if matching:
            # v0.9.9 纠正：隔天旧窗口不再被清空。
            # 旧行为「只剩昨天的窗口就按今天重开一次」等于自动发 20 分钟新窗口，
            # 绕过「单视频限时 + 教师批准补时」。现在保留旧窗口按过期冻结展示，
            # 已保存答案仍可自查上传；补写必须走补时申请。
            first = min(matching, key=lambda item: float(item.get("learning_session_started_at") or 0))
            updated["learning_session_started_at"] = float(first["learning_session_started_at"])
            updated["learning_session_expires_at"] = float(first.get("learning_session_expires_at") or 0)
            updated["learning_session_duration_seconds"] = float(
                first.get("learning_session_duration_seconds") or LEARNING_SESSION_SECONDS
            )
            updated["updated_at"] = runtime_utils.now_text()
            return updated
        now = time.time()
        try:
            requested_duration = int(float(record.get("learning_session_duration_seconds") or LEARNING_SESSION_SECONDS))
        except (TypeError, ValueError):
            requested_duration = LEARNING_SESSION_SECONDS
        requested_duration = min(
            MAX_ANSWER_WINDOW_MINUTES * 60,
            max(MIN_ANSWER_WINDOW_MINUTES * 60, requested_duration),
        )
        updated["learning_session_started_at"] = now
        updated["learning_session_expires_at"] = now + requested_duration
        updated["learning_session_duration_seconds"] = requested_duration
        updated["updated_at"] = runtime_utils.now_text()
        return updated

    def record_for_token(self, token: str) -> dict[str, Any] | None:
        if not token:
            return None
        record = self.tokens.get(token)
        if record:
            return record
        sessions = self.read_sessions()
        record = sessions.get(token)
        if record:
            self.tokens[token] = record
            return record
        return None
